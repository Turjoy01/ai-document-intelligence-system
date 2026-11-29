import json
import uuid
from decimal import Decimal
from typing import Any, Literal

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.errors import NotFoundError
from app.core.security import require_api_key
from app.db.models import ReconciliationResult
from app.db.session import get_db
from app.services.reconciliation import group_reconcile_results
from app.workers.tasks import run_reconciliation_task

router = APIRouter(
    prefix="/api/v1/reconciliation",
    tags=["reconciliation"],
    dependencies=[Depends(require_api_key)],
)


class ReconciliationRunRequest(BaseModel):
    left_document_ids: list[uuid.UUID] = Field(min_length=1)
    right_document_ids: list[uuid.UUID] = Field(min_length=1)
    comparison_type: Literal["pdf_to_pdf", "pdf_to_excel"] = "pdf_to_excel"
    tolerance: Decimal = Field(default=Decimal("0.01"), ge=Decimal("0"))


class ReconciliationQueuedResponse(BaseModel):
    run_id: str
    status: str = "queued"


@router.post(
    "/run",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ReconciliationQueuedResponse,
    summary="Queue PDF-to-PDF or PDF-to-Excel reconciliation",
)
async def start_reconciliation(
    payload: ReconciliationRunRequest,
    settings: Settings = Depends(get_settings),
) -> ReconciliationQueuedResponse:
    run_id = str(uuid.uuid4())
    meta = {
        "run_id": run_id,
        "status": "queued",
        "comparison_type": payload.comparison_type,
        "tolerance": str(payload.tolerance),
        "result_ids": [],
    }
    client = aioredis.from_url(settings.redis_url)
    try:
        await client.setex(f"recon:run:{run_id}", 7 * 86400, json.dumps(meta))
    finally:
        await client.aclose()

    run_reconciliation_task.delay(
        run_id,
        [str(x) for x in payload.left_document_ids],
        [str(x) for x in payload.right_document_ids],
        payload.comparison_type,
        str(payload.tolerance),
    )
    return ReconciliationQueuedResponse(run_id=run_id, status="queued")


@router.get("/{run_id}", summary="Get reconciliation run results")
async def get_reconciliation_run(
    run_id: uuid.UUID,
    db: Any = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    client = aioredis.from_url(settings.redis_url)
    try:
        raw = await client.get(f"recon:run:{run_id}")
    finally:
        await client.aclose()

    if raw is None:
        raise NotFoundError(f"Reconciliation run '{run_id}' not found")

    meta = json.loads(raw)
    result_ids = [uuid.UUID(rid) for rid in meta.get("result_ids", [])]
    rows: list[ReconciliationResult] = []
    if result_ids:
        rows = list(
            (
                await db.scalars(
                    select(ReconciliationResult).where(ReconciliationResult.id.in_(result_ids))
                )
            ).all()
        )
    grouped = group_reconcile_results(rows)
    return {
        "run_id": str(run_id),
        "status": meta.get("status", "completed"),
        "comparison_type": meta.get("comparison_type"),
        "tolerance": meta.get("tolerance"),
        "summary": grouped["summary"],
        "results": grouped["results"],
    }
