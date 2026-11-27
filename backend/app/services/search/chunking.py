from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class TextChunk:
    chunk_index: int
    text: str


def chunk_page_text(text: str, max_chars: int = 1200, overlap: int = 150) -> list[TextChunk]:
    """Split page text into overlapping chunks bounded by max_chars."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [TextChunk(chunk_index=0, text=cleaned)]

    step = max(1, max_chars - overlap)
    chunks: list[TextChunk] = []
    start = 0
    idx = 0
    while start < len(cleaned):
        end = min(len(cleaned), start + max_chars)
        chunks.append(TextChunk(chunk_index=idx, text=cleaned[start:end]))
        if end >= len(cleaned):
            break
        start += step
        idx += 1
    return chunks


def build_invoice_summary_text(invoice: dict[str, Any]) -> str:
    """Render a compact searchable summary for an invoice_summary vector."""
    parts = [
        f"Invoice {invoice.get('invoice_number') or 'unknown'}",
        f"Supplier: {invoice.get('supplier_name') or 'unknown'}",
    ]
    if invoice.get("customer_name"):
        parts.append(f"Customer: {invoice['customer_name']}")
    if invoice.get("invoice_date"):
        parts.append(f"Date: {invoice['invoice_date']}")
    if invoice.get("total") is not None:
        currency = invoice.get("currency") or ""
        parts.append(f"Total: {currency} {invoice['total']}".strip())
    descriptions = [
        str(item.get("description", "")).strip()
        for item in invoice.get("line_items", [])
        if item.get("description")
    ]
    if descriptions:
        parts.append("Items: " + "; ".join(descriptions[:10]))
    return " | ".join(parts)
