from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.config import Settings
from app.db.models import IssueSeverity, PageSource
from app.schemas.extraction import (
    ColumnMappingResult,
    Evidence,
    FieldValue,
    InvoiceExtraction,
    LineItemExtraction,
)
from app.services.ai.grounding import verify_field_grounding
from app.services.ai.normalizers import (
    normalize_currency,
    normalize_invoice_number,
    normalize_supplier,
    parse_date,
    parse_money,
)
from app.services.ai.prompts import (
    EXTRACTION_SYSTEM_PROMPT,
    PROMPT_VERSION,
    SPREADSHEET_MAPPING_SYSTEM_PROMPT,
    build_extraction_user_prompt,
    build_spreadsheet_mapping_user_prompt,
)
from app.services.ai.providers import LLMProvider
from app.services.extraction.types import ExtractedPage

_FIELD_WEIGHTS: dict[str, float] = {
    "total": 3.0,
    "invoice_number": 2.0,
    "supplier_name": 2.0,
    "invoice_date": 1.5,
    "customer_name": 1.0,
    "currency": 1.0,
    "subtotal": 1.0,
    "tax": 1.0,
}

_SYNONYMS: dict[str, str] = {
    "invoice_number": "invoice_number",
    "invoice number": "invoice_number",
    "invoice no": "invoice_number",
    "inv no": "invoice_number",
    "inv #": "invoice_number",
    "invoice #": "invoice_number",
    "bill no": "invoice_number",
    "invoice_date": "invoice_date",
    "invoice date": "invoice_date",
    "date": "invoice_date",
    "supplier_name": "supplier_name",
    "supplier": "supplier_name",
    "vendor": "supplier_name",
    "vendor name": "supplier_name",
    "seller": "supplier_name",
    "customer_name": "customer_name",
    "customer": "customer_name",
    "client": "customer_name",
    "buyer": "customer_name",
    "currency": "currency",
    "curr": "currency",
    "subtotal": "subtotal",
    "sub total": "subtotal",
    "tax": "tax",
    "vat": "tax",
    "gst": "tax",
    "total": "total",
    "grand total": "total",
    "amount due": "total",
    "description": "line_description",
    "item": "line_description",
    "line_description": "line_description",
    "quantity": "quantity",
    "qty": "quantity",
    "unit_price": "unit_price",
    "unit price": "unit_price",
    "price": "unit_price",
    "rate": "unit_price",
    "line_amount": "line_amount",
    "amount": "line_amount",
    "line total": "line_amount",
}


@dataclass(slots=True)
class ProcessedLineItem:
    line_no: int
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    tax_rate: Decimal | None
    confidence: float | None = None
    evidence: dict[str, Any] | None = None


@dataclass(slots=True)
class ProcessedIssue:
    rule_code: str
    severity: IssueSeverity
    field: str | None
    message: str


@dataclass(slots=True)
class ProcessedInvoice:
    span_index: int
    page_start: int | None
    page_end: int | None
    sheet_name: str | None
    invoice_number: str | None
    invoice_number_norm: str | None
    invoice_date: date | None
    due_date: date | None
    supplier_name: str | None
    supplier_norm: str | None
    customer_name: str | None
    currency: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    discount: Decimal | None
    other_charges: Decimal | None
    total: Decimal | None
    extraction_method: str
    overall_confidence: Decimal
    segmentation_uncertain: bool
    field_meta: dict[str, Any]
    raw_llm_output: dict[str, Any] | None
    line_items: list[ProcessedLineItem] = field(default_factory=list)
    issues: list[ProcessedIssue] = field(default_factory=list)


def _compute_overall_confidence(field_meta: dict[str, dict[str, Any]]) -> Decimal:
    w_sum = 0.0
    w_total = 0.0
    for fname, w in _FIELD_WEIGHTS.items():
        conf = float(field_meta.get(fname, {}).get("confidence", 0.0))
        w_sum += conf * w
        w_total += w
    req = ("invoice_number", "invoice_date", "supplier_name", "total")
    present = sum(1 for r in req if field_meta.get(r, {}).get("has_value"))
    completeness = 0.6 + 0.1 * present
    score = min(1.0, max(0.0, (w_sum / w_total) * completeness))
    return Decimal(str(round(score, 3)))


def _post_process(
    ext: InvoiceExtraction,
    *,
    span_index: int,
    page_start: int | None,
    page_end: int | None,
    sheet_name: str | None,
    page_texts: dict[int, str],
    ocr_confs: dict[int, float | None],
    method: str,
    segmentation_uncertain: bool,
    raw_llm_output: dict[str, Any] | None,
) -> ProcessedInvoice:
    field_meta: dict[str, dict[str, Any]] = {}
    issues: list[ProcessedIssue] = []

    def check_grounding(fname: str, fv: FieldValue[str] | None) -> tuple[bool, float]:
        if fv is None or fv.value is None:
            return True, (fv.confidence if fv else 0.0)
        gr = verify_field_grounding(fname_fv := fv, page_texts, is_total=(fname == "total"))
        _ = fname_fv
        pnum = fv.evidence.page if fv.evidence else None
        ocr_factor = 1.0
        if pnum in ocr_confs and ocr_confs[pnum] is not None:
            ocr_factor = min(1.0, max(0.1, float(ocr_confs[pnum] or 0.0) / 90.0))
        adj = round(min(1.0, fv.confidence * gr.confidence_factor * ocr_factor), 3)
        if not gr.grounded and gr.severity and gr.message:
            issues.append(
                ProcessedIssue(
                    rule_code="EVIDENCE_NOT_FOUND",
                    severity=gr.severity,
                    field=fname,
                    message=gr.message,
                )
            )
        return gr.grounded, adj

    def meta_entry(
        fv: FieldValue[str] | None, *, grounded: bool, conf: float, has_val: bool
    ) -> dict[str, Any]:
        if fv is None:
            return {"confidence": 0.0, "grounded": True, "method": method, "has_value": False}
        return {
            "confidence": round(conf, 3),
            "raw": fv.raw,
            "page": fv.evidence.page if fv.evidence else None,
            "snippet": fv.evidence.snippet if fv.evidence else None,
            "sheet": fv.evidence.sheet if fv.evidence else None,
            "row": fv.evidence.row if fv.evidence else None,
            "grounded": grounded,
            "method": method,
            "note": fv.note,
            "has_value": has_val,
        }

    def money_field(fname: str, fv: FieldValue[str] | None) -> tuple[Decimal | None, str | None]:
        g, conf = check_grounding(fname, fv)
        if fv is None or fv.value is None:
            field_meta[fname] = meta_entry(fv, grounded=g, conf=conf, has_val=False)
            return None, None
        val, det_curr = parse_money(fv.value)
        if val is None and fv.raw:
            val, det_curr = parse_money(fv.raw)
        if val is None:
            issues.append(
                ProcessedIssue(
                    rule_code="INVALID_NUMBER",
                    severity=IssueSeverity.ERROR,
                    field=fname,
                    message=f"Invalid money value '{fv.raw or fv.value}'",
                )
            )
        field_meta[fname] = meta_entry(fv, grounded=g, conf=conf, has_val=val is not None)
        return val, det_curr

    def date_field(fname: str, fv: FieldValue[str] | None) -> date | None:
        g, conf = check_grounding(fname, fv)
        if fv is None or fv.value is None:
            if fv is not None and fv.raw:
                _, amb = parse_date(fv.raw)
                if amb:
                    issues.append(
                        ProcessedIssue(
                            rule_code="INVALID_DATE",
                            severity=IssueSeverity.ERROR,
                            field=fname,
                            message=f"Ambiguous date '{fv.raw}'",
                        )
                    )
            field_meta[fname] = meta_entry(fv, grounded=g, conf=conf, has_val=False)
            return None
        val, amb = parse_date(fv.value)
        if val is None:
            issues.append(
                ProcessedIssue(
                    rule_code="INVALID_DATE",
                    severity=IssueSeverity.ERROR,
                    field=fname,
                    message=f"Invalid or ambiguous date '{fv.raw or fv.value}'",
                )
            )
        field_meta[fname] = meta_entry(fv, grounded=g, conf=conf, has_val=val is not None)
        return val

    def str_field(fname: str, fv: FieldValue[str] | None) -> str | None:
        g, conf = check_grounding(fname, fv)
        val = fv.value.strip() if fv and fv.value else None
        field_meta[fname] = meta_entry(fv, grounded=g, conf=conf, has_val=bool(val))
        return val or None

    inv_no = str_field("invoice_number", ext.invoice_number)
    inv_date = date_field("invoice_date", ext.invoice_date)
    due_date = date_field("due_date", ext.due_date)
    supplier = str_field("supplier_name", ext.supplier_name)
    customer = str_field("customer_name", ext.customer_name)

    subtotal, sub_curr = money_field("subtotal", ext.subtotal)
    tax, tax_curr = money_field("tax", ext.tax)
    discount, _ = money_field("discount", ext.discount)
    other_charges, _ = money_field("other_charges", ext.other_charges)
    total, tot_curr = money_field("total", ext.total)

    g_curr, conf_curr = check_grounding("currency", ext.currency)
    curr_iso = normalize_currency(ext.currency.value or ext.currency.raw)
    if curr_iso is None and ext.currency.value is None:
        curr_iso = tot_curr or sub_curr or tax_curr
    if ext.currency.value is not None and curr_iso is None:
        issues.append(
            ProcessedIssue(
                rule_code="INVALID_CURRENCY",
                severity=IssueSeverity.ERROR,
                field="currency",
                message=f"Unrecognized currency '{ext.currency.value}'",
            )
        )
    field_meta["currency"] = meta_entry(
        ext.currency, grounded=g_curr, conf=conf_curr, has_val=curr_iso is not None
    )

    line_items: list[ProcessedLineItem] = []
    for idx, li in enumerate(ext.line_items, start=1):
        qty, _ = parse_money(li.quantity.value or li.quantity.raw)
        up, _ = parse_money(li.unit_price.value or li.unit_price.raw)
        amt, _ = parse_money(li.amount.value or li.amount.raw)
        tr, _ = parse_money(li.tax_rate.value or li.tax_rate.raw) if li.tax_rate else (None, None)
        ev_dict = (
            li.description.evidence.model_dump(mode="json") if li.description.evidence else None
        )
        line_items.append(
            ProcessedLineItem(
                line_no=idx,
                description=li.description.value.strip() if li.description.value else None,
                quantity=qty,
                unit_price=up,
                amount=amt,
                tax_rate=tr,
                confidence=li.description.confidence,
                evidence=ev_dict,
            )
        )

    return ProcessedInvoice(
        span_index=span_index,
        page_start=page_start,
        page_end=page_end,
        sheet_name=sheet_name,
        invoice_number=inv_no,
        invoice_number_norm=normalize_invoice_number(inv_no),
        invoice_date=inv_date,
        due_date=due_date,
        supplier_name=supplier,
        supplier_norm=normalize_supplier(supplier),
        customer_name=customer,
        currency=curr_iso,
        subtotal=subtotal,
        tax=tax,
        discount=discount,
        other_charges=other_charges,
        total=total,
        extraction_method=method,
        overall_confidence=_compute_overall_confidence(field_meta),
        segmentation_uncertain=segmentation_uncertain,
        field_meta=field_meta,
        raw_llm_output=raw_llm_output,
        line_items=line_items,
        issues=issues,
    )


async def extract_invoice_span(
    pages: list[ExtractedPage],
    *,
    span_index: int,
    llm_provider: LLMProvider,
    settings: Settings,
    segmentation_uncertain: bool = False,
) -> ProcessedInvoice:
    """Extract and normalize one invoice span from ExtractedPage objects."""
    raw_pages = [(p.page_number, p.text) for p in pages]
    combined_len = sum(len(t) for _, t in raw_pages)
    truncated = combined_len > settings.llm_max_span_chars
    if truncated and raw_pages:
        half = max(40, settings.llm_max_span_chars // 2)
        joined = "\n".join(f"[PAGE {n}]\n{t}" for n, t in raw_pages)
        prompt_pages = [(raw_pages[0][0], f"{joined[:half]}\n...[TRUNCATED]...\n{joined[-half:]}")]
    else:
        prompt_pages = raw_pages

    source = "ocr" if any(p.source == PageSource.OCR for p in pages) else "native"
    user_prompt = build_extraction_user_prompt(prompt_pages, source=source)

    ext, usage, latency_ms = await llm_provider.extract(
        EXTRACTION_SYSTEM_PROMPT, user_prompt, InvoiceExtraction
    )
    if truncated:
        ext.document_notes.append("TEXT_TRUNCATED_HEAD_TAIL")

    raw_meta: dict[str, Any] = {
        "meta": {
            "provider": llm_provider.provider_name,
            "model": llm_provider.model_name,
            "prompt_version": PROMPT_VERSION,
            "latency_ms": latency_ms,
            "usage": {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cached": usage.cached,
            },
        },
        "extraction": ext.model_dump(mode="json"),
    }
    return _post_process(
        ext,
        span_index=span_index,
        page_start=pages[0].page_number if pages else None,
        page_end=pages[-1].page_number if pages else None,
        sheet_name=None,
        page_texts={p.page_number: p.text for p in pages},
        ocr_confs={p.page_number: p.ocr_confidence for p in pages},
        method=f"llm:{llm_provider.provider_name}",
        segmentation_uncertain=segmentation_uncertain,
        raw_llm_output=raw_meta,
    )


def _fv(val: Any, *, conf: float, sheet: str, row_num: int, snippet: str) -> FieldValue[str]:
    s = str(val).strip() if val is not None else ""
    if not s or s.lower() == "none":
        return FieldValue(
            value=None, raw=None, confidence=0.1, evidence=Evidence(sheet=sheet, row=row_num)
        )
    return FieldValue(
        value=s,
        raw=s,
        confidence=conf,
        evidence=Evidence(sheet=sheet, row=row_num, snippet=snippet[:160]),
    )


async def extract_invoices_from_spreadsheet(
    pages: list[ExtractedPage],
    *,
    llm_provider: LLMProvider | None = None,
) -> list[ProcessedInvoice]:
    """Convert spreadsheet ExtractedPages into ProcessedInvoice records."""
    results: list[ProcessedInvoice] = []
    span_idx = 0

    for page in pages:
        rows = [r for r in (page.structured_rows or []) if not r.get("_is_totals_row")]
        if not rows:
            continue
        sheet = page.sheet_name or f"Sheet{page.page_number}"
        headers = [k for k in rows[0] if not k.startswith("_")]

        mapping: dict[str, str | None] = {h: _SYNONYMS.get(h.strip().lower()) for h in headers}
        matched = sum(1 for v in mapping.values() if v is not None)
        conf = 0.95
        if (matched < 3 or "total" not in mapping.values()) and llm_provider is not None:
            sample = [[str(r.get(h, "")) for h in headers] for r in rows[:3]]
            cm, _, _ = await llm_provider.extract(
                SPREADSHEET_MAPPING_SYSTEM_PROMPT,
                build_spreadsheet_mapping_user_prompt(headers, sample),
                ColumnMappingResult,
            )
            mapping = cm.mapping
            layout = cm.layout
            conf = 0.80
        else:
            has_lines = any(
                v in ("line_description", "quantity", "unit_price") for v in mapping.values()
            )
            layout = "row_per_line" if has_lines else "row_per_invoice"

        rev = {canon: col for col, canon in mapping.items() if canon}
        page_texts = {page.page_number: page.text}

        def get_c(r: dict[str, Any], canon: str, col_map: dict[str, str] = rev) -> Any:
            col = col_map.get(canon)
            return r.get(col) if col else None

        if layout == "row_per_line" and "invoice_number" in rev:
            grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in rows:
                grouped[str(get_c(r, "invoice_number") or "UNKNOWN")].append(r)

            for group_rows in grouped.values():
                first = group_rows[0]
                rnum = int(first.get("_row_number", 2))
                snip = " | ".join(f"{k}: {v}" for k, v in first.items() if not k.startswith("_"))
                lines = []
                for gr in group_rows:
                    gr_num = int(gr.get("_row_number", 2))
                    gsnip = " | ".join(f"{k}: {v}" for k, v in gr.items() if not k.startswith("_"))
                    lines.append(
                        LineItemExtraction(
                            description=_fv(
                                get_c(gr, "line_description"),
                                conf=conf,
                                sheet=sheet,
                                row_num=gr_num,
                                snippet=gsnip,
                            ),
                            quantity=_fv(
                                get_c(gr, "quantity"),
                                conf=conf,
                                sheet=sheet,
                                row_num=gr_num,
                                snippet=gsnip,
                            ),
                            unit_price=_fv(
                                get_c(gr, "unit_price"),
                                conf=conf,
                                sheet=sheet,
                                row_num=gr_num,
                                snippet=gsnip,
                            ),
                            amount=_fv(
                                get_c(gr, "line_amount"),
                                conf=conf,
                                sheet=sheet,
                                row_num=gr_num,
                                snippet=gsnip,
                            ),
                        )
                    )
                ext = InvoiceExtraction(
                    invoice_number=_fv(
                        get_c(first, "invoice_number"),
                        conf=conf,
                        sheet=sheet,
                        row_num=rnum,
                        snippet=snip,
                    ),
                    invoice_date=_fv(
                        get_c(first, "invoice_date"),
                        conf=conf,
                        sheet=sheet,
                        row_num=rnum,
                        snippet=snip,
                    ),
                    supplier_name=_fv(
                        get_c(first, "supplier_name"),
                        conf=conf,
                        sheet=sheet,
                        row_num=rnum,
                        snippet=snip,
                    ),
                    customer_name=_fv(
                        get_c(first, "customer_name"),
                        conf=conf,
                        sheet=sheet,
                        row_num=rnum,
                        snippet=snip,
                    ),
                    currency=_fv(
                        get_c(first, "currency"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip
                    ),
                    subtotal=_fv(
                        get_c(first, "subtotal"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip
                    ),
                    tax=_fv(
                        get_c(first, "tax"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip
                    ),
                    total=_fv(
                        get_c(first, "total"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip
                    ),
                    line_items=lines,
                )
                results.append(
                    _post_process(
                        ext,
                        span_index=span_idx,
                        page_start=page.page_number,
                        page_end=page.page_number,
                        sheet_name=sheet,
                        page_texts=page_texts,
                        ocr_confs={},
                        method="spreadsheet",
                        segmentation_uncertain=False,
                        raw_llm_output=None,
                    )
                )
                span_idx += 1
        else:
            for r in rows:
                rnum = int(r.get("_row_number", 2))
                snip = " | ".join(f"{k}: {v}" for k, v in r.items() if not k.startswith("_"))
                ext = InvoiceExtraction(
                    invoice_number=_fv(
                        get_c(r, "invoice_number"),
                        conf=conf,
                        sheet=sheet,
                        row_num=rnum,
                        snippet=snip,
                    ),
                    invoice_date=_fv(
                        get_c(r, "invoice_date"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip
                    ),
                    supplier_name=_fv(
                        get_c(r, "supplier_name"),
                        conf=conf,
                        sheet=sheet,
                        row_num=rnum,
                        snippet=snip,
                    ),
                    customer_name=_fv(
                        get_c(r, "customer_name"),
                        conf=conf,
                        sheet=sheet,
                        row_num=rnum,
                        snippet=snip,
                    ),
                    currency=_fv(
                        get_c(r, "currency"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip
                    ),
                    subtotal=_fv(
                        get_c(r, "subtotal"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip
                    ),
                    tax=_fv(get_c(r, "tax"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip),
                    total=_fv(
                        get_c(r, "total"), conf=conf, sheet=sheet, row_num=rnum, snippet=snip
                    ),
                )
                results.append(
                    _post_process(
                        ext,
                        span_index=span_idx,
                        page_start=page.page_number,
                        page_end=page.page_number,
                        sheet_name=sheet,
                        page_texts=page_texts,
                        ocr_confs={},
                        method="spreadsheet",
                        segmentation_uncertain=False,
                        raw_llm_output=None,
                    )
                )
                span_idx += 1

    return results
