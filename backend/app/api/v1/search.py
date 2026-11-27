from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.invoices import invoice_to_summary
from app.core.config import Settings, get_settings
from app.core.errors import ValidationError
from app.core.security import require_api_key
from app.db.models import ReviewStatus
from app.db.session import get_db
from app.schemas.search import SearchResponse, SearchResultItem
from app.services.search.engine import SearchFilters, hybrid_search

router = APIRouter(
    prefix="/api/v1/search",
    tags=["search"],
    dependencies=[Depends(require_api_key)],
)


@router.get("", response_model=SearchResponse)
async def search_invoices(
    q: str | None = Query(default=None, description="Free-text search query"),
    mode: Literal["keyword", "semantic", "hybrid"] = Query(default="hybrid"),
    supplier: str | None = Query(default=None),
    invoice_number: str | None = Query(default=None),
    currency: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    amount_min: Decimal | None = Query(default=None),
    amount_max: Decimal | None = Query(default=None),
    status: ReviewStatus | None = Query(default=None),
    has_issues: bool | None = Query(default=None),
    rule_code: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SearchResponse:
    offset = 0
    if cursor is not None:
        try:
            offset = max(0, int(cursor))
        except ValueError as exc:
            raise ValidationError("Invalid search cursor") from exc

    filters = SearchFilters(
        q=q,
        mode=mode,
        supplier=supplier,
        invoice_number=invoice_number,
        currency=currency,
        date_from=date_from,
        date_to=date_to,
        amount_min=amount_min,
        amount_max=amount_max,
        status=status,
        has_issues=has_issues,
        rule_code=rule_code,
    )
    hits, next_offset = await hybrid_search(db, filters, settings, limit=limit, offset=offset)
    return SearchResponse(
        items=[
            SearchResultItem(
                invoice_id=h.invoice_id,
                document_id=h.document_id,
                score=h.score,
                match_type=h.match_type,
                snippet=h.snippet,
                invoice=invoice_to_summary(h.invoice),
                page=h.page,
            )
            for h in hits
        ],
        next_cursor=str(next_offset) if next_offset is not None else None,
    )
