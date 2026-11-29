import re
from dataclasses import dataclass

from app.schemas.extraction import SegmentationDecision
from app.services.ai.normalizers import normalize_invoice_number
from app.services.ai.prompts import SEGMENTATION_SYSTEM_PROMPT, build_segmentation_user_prompt
from app.services.ai.providers import LLMProvider

_HEADER_KW_RE = re.compile(r"(?i)\b(?:tax\s+invoice|invoice|bill\s+of\s+sale|receipt)\b")
_INV_NUM_RE = re.compile(
    r"(?i)\b(?:invoice\s*(?:no\.?|number|#)|inv\b\s*#?)\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-/]{2,30})"
)
_PAGE_ONE_RE = re.compile(r"(?i)\bpage\s+1\s*(?:of|/)\s*\d+\b")
_TOTAL_PRESENT_RE = re.compile(r"(?im)^\s*(?:grand\s+total|total\s+due|amount\s+due|total)\b")


@dataclass(slots=True)
class PageInput:
    page_number: int
    text: str


@dataclass(slots=True)
class InvoiceSpan:
    span_index: int
    page_start: int
    page_end: int
    uncertain: bool = False
    reason: str = "single_document"


def _extract_inv_candidate(text: str) -> str | None:
    m = _INV_NUM_RE.search(text[:1200])
    if not m:
        return None
    return normalize_invoice_number(m.group(1))


def _has_top_invoice_header(text: str) -> bool:
    top_slice = text[: max(200, len(text) // 4)]
    return bool(_HEADER_KW_RE.search(top_slice))


async def segment_pages(
    pages: list[PageInput],
    *,
    llm_provider: LLMProvider | None = None,
) -> list[InvoiceSpan]:
    """Segment extracted pages into contiguous invoice spans using heuristics then LLM fallback."""
    if not pages:
        return []
    if len(pages) == 1:
        pno = pages[0].page_number
        return [InvoiceSpan(span_index=0, page_start=pno, page_end=pno)]

    boundaries: list[tuple[int, bool, str]] = [(0, False, "first_page")]
    prev_cand = _extract_inv_candidate(pages[0].text)
    prev_has_total = bool(_TOTAL_PRESENT_RE.search(pages[0].text))

    for idx in range(1, len(pages)):
        curr = pages[idx]
        prev = pages[idx - 1]
        curr_cand = _extract_inv_candidate(curr.text)
        curr_page_one = bool(_PAGE_ONE_RE.search(curr.text[:400]))
        curr_header = _has_top_invoice_header(curr.text)

        is_new = False
        uncertain = False
        reason = "continuation"

        if curr_cand and prev_cand and curr_cand != prev_cand:
            is_new = True
            reason = "invoice_number_changed"
        elif curr_page_one and (curr_header or prev_has_total):
            is_new = True
            reason = "page_1_reset"
        elif curr_header and prev_has_total and curr_cand is None and prev_cand is None:
            if llm_provider is not None:
                decision, _, _ = await llm_provider.extract(
                    SEGMENTATION_SYSTEM_PROMPT,
                    build_segmentation_user_prompt(prev.text[-600:], curr.text[:600]),
                    SegmentationDecision,
                )
                is_new = decision.is_new_invoice
                reason = f"llm:{decision.reason[:80]}"
            else:
                is_new = True
                uncertain = True
                reason = "heuristic_header_after_total"
        elif curr_header and not prev_cand and curr_cand:
            is_new = True
            reason = "new_invoice_number_appeared"

        if is_new:
            boundaries.append((idx, uncertain, reason))

        if curr_cand:
            prev_cand = curr_cand
        prev_has_total = bool(_TOTAL_PRESENT_RE.search(curr.text))

    spans: list[InvoiceSpan] = []
    for s_idx, (start_i, uncertain, reason) in enumerate(boundaries):
        end_i = boundaries[s_idx + 1][0] - 1 if s_idx + 1 < len(boundaries) else len(pages) - 1
        spans.append(
            InvoiceSpan(
                span_index=s_idx,
                page_start=pages[start_i].page_number,
                page_end=pages[end_i].page_number,
                uncertain=uncertain,
                reason=reason,
            )
        )
    return spans
