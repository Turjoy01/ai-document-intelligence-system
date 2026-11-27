import asyncio
import hashlib
import json
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TypeVar

import redis.asyncio as aioredis
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.core.errors import LlmInvalidOutputError, LlmRateLimitedError, LlmUnavailableError
from app.schemas.extraction import (
    ColumnMappingResult,
    Evidence,
    FieldValue,
    InvoiceExtraction,
    LineItemExtraction,
    SegmentationDecision,
)
from app.services.ai.prompts import PROMPT_VERSION

SchemaT = TypeVar("SchemaT", bound=BaseModel)


@dataclass(frozen=True, slots=True)
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached: bool = False


class LLMProvider(ABC):
    provider_name: str
    model_name: str

    @abstractmethod
    async def extract(
        self,
        system: str,
        user: str,
        schema: type[SchemaT],
    ) -> tuple[SchemaT, LLMUsage, int]:
        """Run structured extraction returning (parsed, usage, latency_ms)."""


class _CacheAndLimiter:
    def __init__(self, redis_url: str, rpm: int) -> None:
        self._redis_url = redis_url
        self._rpm = max(1, rpm)
        self._mem_cache: dict[str, str] = {}

    async def acquire(self) -> None:
        if not self._redis_url:
            return
        client: aioredis.Redis = aioredis.from_url(self._redis_url, socket_connect_timeout=1)  # type: ignore[no-untyped-call]
        try:
            bucket = int(time.time() // 60)
            key = f"docint:llm_rpm:{bucket}"
            count = await client.incr(key)
            if count == 1:
                await client.expire(key, 65)
            if count > self._rpm:
                raise LlmRateLimitedError("LLM RPM budget exceeded")
        except LlmRateLimitedError:
            raise
        except Exception:
            return
        finally:
            await client.aclose()

    async def get_cache(self, key: str) -> str | None:
        if key in self._mem_cache:
            return self._mem_cache[key]
        if not self._redis_url:
            return None
        client: aioredis.Redis = aioredis.from_url(self._redis_url, socket_connect_timeout=1)  # type: ignore[no-untyped-call]
        try:
            val = await client.get(key)
            if isinstance(val, bytes):
                decoded = val.decode("utf-8")
                self._mem_cache[key] = decoded
                return decoded
            return str(val) if val is not None else None
        except Exception:
            return None
        finally:
            await client.aclose()

    async def set_cache(self, key: str, value: str, ttl_sec: int = 86400) -> None:
        self._mem_cache[key] = value
        if not self._redis_url:
            return
        client: aioredis.Redis = aioredis.from_url(self._redis_url, socket_connect_timeout=1)  # type: ignore[no-untyped-call]
        try:
            await client.setex(key, ttl_sec, value)
        except Exception:
            return
        finally:
            await client.aclose()


def _cache_key(provider: str, model: str, system: str, user: str) -> str:
    h = hashlib.sha256(f"{PROMPT_VERSION}|{provider}|{model}|{system}|{user}".encode()).hexdigest()
    return f"docint:llm_cache:{h}"


class BaseRetryLLMProvider(LLMProvider):
    """Shared retry, semaphore, RPM bucket, caching, and 1-shot JSON repair."""

    def __init__(self, settings: Settings, provider_name: str, model_name: str) -> None:
        self._settings = settings
        self.provider_name = provider_name
        self.model_name = model_name
        self._sem = asyncio.Semaphore(max(1, settings.llm_max_concurrency))
        self._limiter = _CacheAndLimiter(settings.redis_url, settings.llm_rpm)

    @abstractmethod
    async def _call_raw(
        self, system: str, user: str, schema: type[SchemaT]
    ) -> tuple[str, int, int]:
        """Execute raw vendor call returning (raw_json, input_tokens, output_tokens)."""

    async def extract(
        self,
        system: str,
        user: str,
        schema: type[SchemaT],
    ) -> tuple[SchemaT, LLMUsage, int]:
        t0 = time.perf_counter()
        ckey = _cache_key(self.provider_name, self.model_name, system, user)
        cached_raw = await self._limiter.get_cache(ckey)
        if cached_raw is not None:
            try:
                parsed = schema.model_validate_json(cached_raw)
                return parsed, LLMUsage(cached=True), int((time.perf_counter() - t0) * 1000)
            except ValidationError:
                pass

        async with self._sem:
            last_exc: Exception | None = None
            raw_text = ""
            in_tok = 0
            out_tok = 0
            for attempt in range(3):
                try:
                    await self._limiter.acquire()
                    raw_text, in_tok, out_tok = await asyncio.wait_for(
                        self._call_raw(system, user, schema),
                        timeout=self._settings.llm_timeout_sec,
                    )
                    break
                except LlmRateLimitedError as exc:
                    last_exc = exc
                except TimeoutError:
                    last_exc = LlmUnavailableError("LLM request timed out")
                except Exception as exc:
                    msg = str(exc).lower()
                    if "429" in msg or "rate" in msg or "quota" in msg:
                        last_exc = LlmRateLimitedError(str(exc))
                    elif any(c in msg for c in ("500", "502", "503", "504")):
                        last_exc = LlmUnavailableError(str(exc))
                    else:
                        raise LlmUnavailableError(str(exc)) from exc
                await asyncio.sleep((0.5 * (2**attempt)) + random.uniform(0, 0.25))
            else:
                if isinstance(last_exc, LlmRateLimitedError):
                    raise last_exc
                raise LlmUnavailableError(str(last_exc) if last_exc else "LLM failed")

            try:
                parsed = schema.model_validate_json(raw_text)
            except ValidationError as exc:
                repair_prompt = (
                    f"Fix invalid JSON. Error: {exc}\nPrevious: {raw_text[:2000]}\n"
                    "Return ONLY valid JSON matching the schema."
                )
                try:
                    repaired, in2, out2 = await asyncio.wait_for(
                        self._call_raw(system, repair_prompt, schema),
                        timeout=self._settings.llm_timeout_sec,
                    )
                    parsed = schema.model_validate_json(repaired)
                    in_tok += in2
                    out_tok += out2
                except Exception as repair_exc:
                    raise LlmInvalidOutputError(f"Invalid LLM JSON: {repair_exc}") from repair_exc

        await self._limiter.set_cache(ckey, parsed.model_dump_json())
        return (
            parsed,
            LLMUsage(input_tokens=in_tok, output_tokens=out_tok, cached=False),
            int((time.perf_counter() - t0) * 1000),
        )


class GeminiProvider(BaseRetryLLMProvider):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings, "gemini", settings.gemini_model)
        if not settings.gemini_api_key:
            raise LlmUnavailableError("GEMINI_API_KEY is not configured")
        from google import genai

        self._client = genai.Client(api_key=settings.gemini_api_key)

    async def _call_raw(
        self, system: str, user: str, schema: type[SchemaT]
    ) -> tuple[str, int, int]:
        from google.genai import types

        cfg = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.0,
        )
        resp = await asyncio.to_thread(
            self._client.models.generate_content,
            model=self.model_name,
            contents=user,
            config=cfg,
        )
        meta = getattr(resp, "usage_metadata", None)
        return (
            resp.text or "{}",
            int(getattr(meta, "prompt_token_count", 0) or 0),
            int(getattr(meta, "candidates_token_count", 0) or 0),
        )


class OpenAIProvider(BaseRetryLLMProvider):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings, "openai", settings.openai_model)
        if not settings.openai_api_key:
            raise LlmUnavailableError("OPENAI_API_KEY is not configured")
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=settings.openai_api_key)

    async def _call_raw(
        self, system: str, user: str, schema: type[SchemaT]
    ) -> tuple[str, int, int]:
        resp = await self._client.beta.chat.completions.parse(
            model=self.model_name,
            temperature=0.0,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            response_format=schema,
        )
        u = resp.usage
        return (
            resp.choices[0].message.content or "{}",
            int(getattr(u, "prompt_tokens", 0) or 0),
            int(getattr(u, "completion_tokens", 0) or 0),
        )


class MockProvider(LLMProvider):
    """Deterministic regex/template extractor for offline tests and CI; labeled provider=mock."""

    provider_name = "mock"
    model_name = "mock-regex-v1"

    _PAGE_SPLIT_RE = re.compile(r"\[PAGE\s+(\d+)\]\n")

    async def extract(
        self,
        system: str,
        user: str,
        schema: type[SchemaT],
    ) -> tuple[SchemaT, LLMUsage, int]:
        t0 = time.perf_counter()
        _ = system
        if schema is SegmentationDecision:
            curr_m = re.search(r"<current_page_head>\n(.*?)\n</current_page_head>", user, re.S)
            curr = curr_m.group(1) if curr_m else user
            is_new = bool(re.search(r"(?i)\b(?:tax\s+)?invoice\s*(?:#|no\.?|number)?\s*[:#]", curr))
            parsed: BaseModel = SegmentationDecision(
                is_new_invoice=is_new,
                reason="mock header match" if is_new else "mock continuation",
            )
        elif schema is ColumnMappingResult:
            parsed = self._mock_column_mapping(user)
        elif schema is InvoiceExtraction:
            parsed = self._mock_invoice(user)
        else:
            raise LlmInvalidOutputError(f"MockProvider does not support schema {schema.__name__}")

        return (
            parsed,  # type: ignore[return-value]
            LLMUsage(input_tokens=len(user) // 4, output_tokens=128),
            int((time.perf_counter() - t0) * 1000),
        )

    def _mock_column_mapping(self, user: str) -> ColumnMappingResult:
        headers_m = re.search(r"Headers:\s*(\[.*?\])", user)
        headers: list[str] = json.loads(headers_m.group(1).replace("'", '"')) if headers_m else []
        synonyms = {
            "inv no": "invoice_number",
            "invoice no": "invoice_number",
            "invoice #": "invoice_number",
            "date": "invoice_date",
            "vendor": "supplier_name",
            "supplier": "supplier_name",
            "customer": "customer_name",
            "client": "customer_name",
            "curr": "currency",
            "currency": "currency",
            "subtotal": "subtotal",
            "tax": "tax",
            "total": "total",
            "item": "line_description",
            "description": "line_description",
            "qty": "quantity",
            "unit price": "unit_price",
            "amount": "line_amount",
        }
        mapping = {h: synonyms.get(h.strip().lower()) for h in headers}
        has_lines = any(
            v in ("line_description", "quantity", "unit_price") for v in mapping.values()
        )
        return ColumnMappingResult(
            mapping=mapping,
            layout="row_per_line" if has_lines else "row_per_invoice",
        )

    def _mock_invoice(self, user: str) -> InvoiceExtraction:
        pages: list[tuple[int, str]] = []
        parts = self._PAGE_SPLIT_RE.split(user)
        if len(parts) > 1:
            for i in range(1, len(parts), 2):
                pages.append((int(parts[i]), parts[i + 1]))
        else:
            pages.append((1, user))

        def find_field(patterns: list[str], conf: float = 0.92) -> FieldValue[str]:
            for pnum, ptext in pages:
                for pat in patterns:
                    m = re.search(pat, ptext, re.IGNORECASE | re.MULTILINE)
                    if m:
                        raw_val = m.group(1).strip()
                        line = m.group(0).strip()[:160]
                        return FieldValue(
                            value=raw_val,
                            raw=raw_val,
                            confidence=conf,
                            evidence=Evidence(page=pnum, snippet=line),
                        )
            return FieldValue(value=None, raw=None, confidence=0.1, note="not found in document")

        inv_no = find_field([r"(?:Invoice\s*(?:Number|No\.?|#)|Inv\s*#)\s*[:\-]?\s*([A-Z0-9\-/]+)"])
        inv_date = find_field(
            [
                r"(?:Invoice\s*Date|Date)\s*[:\-]?\s*([0-9]{4}[-/][0-9]{2}[-/][0-9]{2}|[0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{2,4})"
            ]
        )
        due_date = find_field([r"Due\s*Date\s*[:\-]?\s*([0-9]{4}[-/][0-9]{2}[-/][0-9]{2})"])
        supplier = find_field([r"(?:Supplier|Vendor|From|Seller)\s*[:\-]\s*(.+)"])
        customer = find_field([r"(?:Bill\s*To|Customer|Buyer|Client|To)\s*[:\-]\s*(.+)"])
        currency = find_field([r"Currency\s*[:\-]\s*([A-Z]{3}|\$|৳|€|£)"], conf=0.9)
        if currency.value is None:
            for pnum, ptext in pages:
                cm = re.search(r"(BDT|USD|EUR|GBP|৳|\$|€|£)", ptext)
                if cm:
                    sym = cm.group(1)
                    currency = FieldValue(
                        value=sym,
                        raw=sym,
                        confidence=0.6 if sym == "$" else 0.88,
                        evidence=Evidence(page=pnum, snippet=cm.group(0)),
                    )
                    break

        money_pat = r"([\(]?[৳$€£]?\s*[0-9০-৯][0-9০-৯,.\s]*[\)]?)"
        subtotal = find_field([rf"Sub\s*Total\s*[:\-]?\s*{money_pat}"])
        tax = find_field([rf"(?:Tax|VAT|GST)(?:\s*\([^)]*\))?\s*[:\-]?\s*{money_pat}"])
        discount = find_field([rf"Discount\s*[:\-]?\s*{money_pat}"])
        other = find_field([rf"Other\s*Charges\s*[:\-]?\s*{money_pat}"])
        total = find_field(
            [rf"(?:Grand\s*Total|Total\s*Due|Amount\s*Due|^Total)\s*[:\-]?\s*{money_pat}"]
        )

        line_items: list[LineItemExtraction] = []
        pipe_re = re.compile(
            r"^(?P<desc>[^|\n]+?)\s*\|\s*(?P<qty>\d+(?:\.\d+)?)\s*\|\s*"
            r"(?P<price>[৳$€£]?\s*\d[\d,]*(?:\.\d+)?)\s*\|\s*"
            r"(?P<amt>[৳$€£]?\s*\d[\d,]*(?:\.\d+)?)$",
            re.MULTILINE,
        )
        space_re = re.compile(
            r"^(?P<desc>[A-Za-z][A-Za-z0-9\s\-/&.,]{2,50}?)\s+"
            r"(?P<qty>\d+(?:\.\d+)?)\s+"
            r"(?P<price>[৳$€£]?\s*\d[\d,]*(?:\.\d+)?)\s+"
            r"(?P<amt>[৳$€£]?\s*\d[\d,]*(?:\.\d+)?)$",
            re.MULTILINE,
        )
        for pnum, ptext in pages:
            matches = list(pipe_re.finditer(ptext)) or list(space_re.finditer(ptext))
            for m in matches:
                snippet = m.group(0).strip()[:160]
                ev = Evidence(page=pnum, snippet=snippet)
                line_items.append(
                    LineItemExtraction(
                        description=FieldValue(
                            value=m.group("desc").strip(),
                            raw=m.group("desc").strip(),
                            confidence=0.9,
                            evidence=ev,
                        ),
                        quantity=FieldValue(
                            value=m.group("qty"),
                            raw=m.group("qty"),
                            confidence=0.9,
                            evidence=ev,
                        ),
                        unit_price=FieldValue(
                            value=m.group("price").strip(),
                            raw=m.group("price").strip(),
                            confidence=0.9,
                            evidence=ev,
                        ),
                        amount=FieldValue(
                            value=m.group("amt").strip(),
                            raw=m.group("amt").strip(),
                            confidence=0.9,
                            evidence=ev,
                        ),
                    )
                )

        return InvoiceExtraction(
            invoice_number=inv_no,
            invoice_date=inv_date,
            due_date=due_date if due_date.value is not None else None,
            supplier_name=supplier,
            customer_name=customer,
            currency=currency,
            subtotal=subtotal,
            tax=tax,
            discount=discount if discount.value is not None else None,
            other_charges=other if other.value is not None else None,
            total=total,
            line_items=line_items,
            document_notes=[],
        )


def get_llm_provider(settings: Settings) -> LLMProvider:
    provider = settings.llm_provider.strip().lower()
    if provider == "gemini":
        return GeminiProvider(settings)
    if provider == "openai":
        return OpenAIProvider(settings)
    return MockProvider()
