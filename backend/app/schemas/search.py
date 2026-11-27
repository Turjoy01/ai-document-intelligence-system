from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.schemas.invoices import InvoiceSummary


class SearchResultItem(BaseModel):
    invoice_id: UUID
    document_id: UUID
    score: float
    match_type: Literal["keyword", "semantic", "both"]
    snippet: str | None = None
    invoice: InvoiceSummary
    page: int | None = None


class SearchResponse(BaseModel):
    items: list[SearchResultItem]
    next_cursor: str | None = None
