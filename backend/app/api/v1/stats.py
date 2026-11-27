from __future__ import annotations

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import require_api_key
from app.db.models import DocStatus, Document, Invoice, ProcessingEvent, StageStatus
from app.db.session import get_db
from app.schemas.stats import ErrorCodeCount, StageDurationStats, StatsResponse

router = APIRouter(
    prefix="/api/v1/stats",
    tags=["operations"],
    dependencies=[Depends(require_api_key)],
)


async def _get_queue_depth(redis_url: str) -> dict[str, int]:
    client = aioredis.from_url(redis_url, socket_connect_timeout=1.5)
    try:
        return {
            q: int(await client.llen(q))
            for q in ("default", "ocr", "ai")
        }
    except Exception:
        return {}
    finally:
        await client.aclose()


@router.get("", response_model=StatsResponse)
async def get_stats(
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> StatsResponse:
    doc_rows = (
        await db.execute(select(Document.status, func.count()).group_by(Document.status))
    ).all()
    docs_by_status = {
        str(st.value if hasattr(st, "value") else st): int(cnt) for st, cnt in doc_rows
    }
    total_docs = sum(docs_by_status.values())

    completed_cnt = (
        docs_by_status.get(DocStatus.COMPLETED.value, 0)
        + docs_by_status.get(DocStatus.COMPLETED_WITH_ISSUES.value, 0)
        + docs_by_status.get(DocStatus.NEEDS_REVIEW.value, 0)
    )
    failed_cnt = docs_by_status.get(DocStatus.FAILED.value, 0)
    terminal = completed_cnt + failed_cnt
    success_rate = round(completed_cnt / terminal, 4) if terminal > 0 else 0.0
    failure_rate = round(failed_cnt / terminal, 4) if terminal > 0 else 0.0

    inv_rows = (
        await db.execute(
            select(Invoice.review_status, func.count()).group_by(Invoice.review_status)
        )
    ).all()
    inv_by_status = {
        str(st.value if hasattr(st, "value") else st): int(cnt) for st, cnt in inv_rows
    }

    stage_rows = (
        await db.execute(
            select(
                ProcessingEvent.stage,
                func.count(),
                func.avg(ProcessingEvent.duration_ms),
                func.percentile_cont(0.95).within_group(ProcessingEvent.duration_ms),
            )
            .where(
                ProcessingEvent.status == StageStatus.SUCCEEDED,
                ProcessingEvent.duration_ms.is_not(None),
            )
            .group_by(ProcessingEvent.stage)
        )
    ).all()
    stage_durations = [
        StageDurationStats(
            stage=str(stage),
            count=int(cnt),
            avg_ms=round(float(avg_ms or 0.0), 2),
            p95_ms=round(float(p95_ms or 0.0), 2),
        )
        for stage, cnt, avg_ms, p95_ms in stage_rows
    ]

    err_rows = (
        await db.execute(
            select(Document.error_code, func.count().label("cnt"))
            .where(Document.error_code.is_not(None))
            .group_by(Document.error_code)
            .order_by(desc("cnt"))
            .limit(10)
        )
    ).all()
    top_errors = [
        ErrorCodeCount(error_code=str(code), count=int(cnt))
        for code, cnt in err_rows
    ]

    queue_depth = await _get_queue_depth(settings.redis_url)
    return StatsResponse(
        documents_by_status=docs_by_status,
        invoices_by_review_status=inv_by_status,
        total_documents=total_docs,
        success_rate=success_rate,
        failure_rate=failure_rate,
        stage_durations=stage_durations,
        top_error_codes=top_errors,
        queue_depth=queue_depth,
    )
