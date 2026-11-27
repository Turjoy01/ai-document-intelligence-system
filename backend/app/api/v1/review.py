from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.invoices import invoice_to_summary
from app.core.errors import ValidationError
from app.core.security import require_api_key
from app.db.models import Invoice, IssueSeverity, ReviewStatus
from app.db.session import get_db
from app.schemas.invoices import ReviewQueueItem, ReviewQueueResponse

router = APIRouter(
    prefix="/api/v1/review",
    tags=["review"],
    dependencies=[Depends(require_api_key)],
)

_SEVERITY_RANK = {
    IssueSeverity.ERROR: 3,
    IssueSeverity.WARNING: 2,
    IssueSeverity.INFO: 1,
}


def _max_severity(inv: Invoice) -> tuple[int, IssueSeverity | None, int]:
    unresolved = [iss for iss in inv.issues if not iss.resolved]
    if not unresolved:
        return 0, None, 0
    best = max(unresolved, key=lambda i: _SEVERITY_RANK.get(i.severity, 0))
    return _SEVERITY_RANK.get(best.severity, 0), best.severity, len(unresolved)


@router.get("/queue", response_model=ReviewQueueResponse)
async def get_review_queue(
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> ReviewQueueResponse:
    offset = 0
    if cursor is not None:
        try:
            offset = max(0, int(cursor))
        except ValueError as exc:
            raise ValidationError("Invalid queue cursor") from exc

    stmt = (
        select(Invoice)
        .where(Invoice.review_status == ReviewStatus.NEEDS_REVIEW)
        .options(selectinload(Invoice.issues))
    )
    invoices = list((await db.scalars(stmt)).all())

    ranked: list[tuple[int, float, Invoice, IssueSeverity | None, int]] = []
    for inv in invoices:
        sev_rank, max_sev, unresolved_cnt = _max_severity(inv)
        conf = float(inv.overall_confidence) if inv.overall_confidence is not None else -1.0
        ranked.append((sev_rank, conf, inv, max_sev, unresolved_cnt))

    ranked.sort(key=lambda item: (-item[0], item[1], item[2].created_at))
    page = ranked[offset : offset + limit]
    next_cursor = str(offset + limit) if len(ranked) > offset + limit else None

    return ReviewQueueResponse(
        items=[
            ReviewQueueItem(
                invoice=invoice_to_summary(inv),
                max_severity=max_sev,
                unresolved_issue_count=unresolved_cnt,
            )
            for _, _, inv, max_sev, unresolved_cnt in page
        ],
        next_cursor=next_cursor,
    )
