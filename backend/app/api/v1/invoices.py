from __future__ import annotations

import base64
import importlib
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.security import require_api_key
from app.db.models import (
    Correction,
    Invoice,
    InvoiceLineItem,
    IssueSeverity,
    ReviewStatus,
)
from app.db.session import get_db
from app.schemas.invoices import (
    CorrectionResponse,
    CorrectionsListResponse,
    InvoiceDetailResponse,
    InvoiceListResponse,
    InvoicePatchRequest,
    InvoiceSummary,
    LineItemResponse,
    ReviewDecisionRequest,
    ValidationIssueResponse,
)
from app.services.ai.normalizers import (
    normalize_currency,
    normalize_invoice_number,
    normalize_supplier,
)
from app.services.search.engine import SearchFilters, apply_invoice_filters

router = APIRouter(
    prefix="/api/v1/invoices",
    tags=["invoices"],
    dependencies=[Depends(require_api_key)],
)

_MONEY_FIELDS = frozenset({"subtotal", "tax", "discount", "other_charges", "total"})
_DATE_FIELDS = frozenset({"invoice_date", "due_date"})
_TEXT_FIELDS = frozenset({"invoice_number", "supplier_name", "customer_name", "currency"})
_EDITABLE_FIELDS = _MONEY_FIELDS | _DATE_FIELDS | _TEXT_FIELDS


def _encode_cursor(ts: datetime, inv_id: UUID) -> str:
    raw = f"{ts.isoformat()}|{inv_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ts_str, id_str = raw.split("|", 1)
        return datetime.fromisoformat(ts_str), UUID(id_str)
    except Exception as exc:
        raise ValidationError("Invalid pagination cursor") from exc


def invoice_to_summary(inv: Invoice) -> InvoiceSummary:
    return InvoiceSummary(
        id=inv.id,
        document_id=inv.document_id,
        span_index=inv.span_index,
        page_start=inv.page_start,
        page_end=inv.page_end,
        sheet_name=inv.sheet_name,
        invoice_number=inv.invoice_number,
        invoice_date=inv.invoice_date,
        due_date=inv.due_date,
        supplier_name=inv.supplier_name,
        customer_name=inv.customer_name,
        currency=inv.currency,
        subtotal=inv.subtotal,
        tax=inv.tax,
        discount=inv.discount,
        other_charges=inv.other_charges,
        total=inv.total,
        extraction_method=inv.extraction_method,
        overall_confidence=inv.overall_confidence,
        review_status=inv.review_status,
        segmentation_uncertain=inv.segmentation_uncertain,
        created_at=inv.created_at,
        updated_at=inv.updated_at,
    )


def invoice_to_detail(inv: Invoice) -> InvoiceDetailResponse:
    summary = invoice_to_summary(inv)
    return InvoiceDetailResponse(
        **summary.model_dump(),
        invoice_number_norm=inv.invoice_number_norm,
        supplier_norm=inv.supplier_norm,
        field_meta=inv.field_meta or {},
        line_items=[
            LineItemResponse(
                id=li.id,
                line_no=li.line_no,
                description=li.description,
                quantity=li.quantity,
                unit_price=li.unit_price,
                amount=li.amount,
                tax_rate=li.tax_rate,
                meta=li.meta or {},
            )
            for li in sorted(inv.line_items, key=lambda x: x.line_no)
        ],
        issues=[
            ValidationIssueResponse(
                id=iss.id,
                rule_code=iss.rule_code,
                severity=iss.severity,
                field=iss.field,
                message=iss.message,
                expected=iss.expected,
                actual=iss.actual,
                resolved=iss.resolved,
                created_at=iss.created_at,
            )
            for iss in sorted(inv.issues, key=lambda x: x.created_at)
        ],
        corrections=[
            CorrectionResponse(
                id=c.id,
                field=c.field,
                old_value=c.old_value,
                new_value=c.new_value,
                reason=c.reason,
                corrected_by=c.corrected_by,
                corrected_at=c.corrected_at,
            )
            for c in sorted(inv.corrections, key=lambda x: x.corrected_at, reverse=True)
        ],
    )


def _parse_field_value(field: str, raw: str | None) -> Any:
    if field not in _EDITABLE_FIELDS:
        raise ValidationError(f"Field '{field}' is not editable")
    if raw is None or raw.strip() == "":
        return None
    val = raw.strip()
    if field in _MONEY_FIELDS:
        try:
            return Decimal(val)
        except InvalidOperation as exc:
            raise ValidationError(f"Invalid decimal value for '{field}': {val}") from exc
    if field in _DATE_FIELDS:
        try:
            return date.fromisoformat(val)
        except ValueError as exc:
            raise ValidationError(f"Invalid ISO date for '{field}': {val}") from exc
    if field == "currency":
        norm = normalize_currency(val)
        if norm is None or len(norm) != 3:
            raise ValidationError(f"Invalid ISO currency code: {val}")
        return norm
    return val


async def _load_invoice_full(db: AsyncSession, invoice_id: UUID) -> Invoice:
    stmt = (
        select(Invoice)
        .where(Invoice.id == invoice_id)
        .options(
            selectinload(Invoice.line_items),
            selectinload(Invoice.issues),
            selectinload(Invoice.corrections),
        )
    )
    inv = await db.scalar(stmt)
    if inv is None:
        raise NotFoundError("Invoice not found")
    return inv


async def _revalidate_invoice(db: AsyncSession, inv: Invoice, settings: Settings) -> None:
    """Delegate to Phase 3 validation engine if installed; otherwise recompute review_status."""
    try:
        val_mod = importlib.import_module("app.services.validation")
        if hasattr(val_mod, "revalidate_invoice_async"):
            await val_mod.revalidate_invoice_async(db, inv, settings)
            return
    except ModuleNotFoundError:
        pass

    has_unresolved_error = any(
        not iss.resolved and iss.severity == IssueSeverity.ERROR for iss in inv.issues
    )
    missing_required = any(
        getattr(inv, req) is None
        for req in ("invoice_number", "invoice_date", "supplier_name", "total")
    )
    low_conf = (
        inv.overall_confidence is None
        or float(inv.overall_confidence) < settings.review_conf_threshold
    )
    if has_unresolved_error or missing_required or low_conf or inv.segmentation_uncertain:
        inv.review_status = ReviewStatus.NEEDS_REVIEW
    elif inv.review_status != ReviewStatus.REJECTED:
        inv.review_status = ReviewStatus.AUTO_OK


@router.get("", response_model=InvoiceListResponse)
async def list_invoices(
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
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> InvoiceListResponse:
    filters = SearchFilters(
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
    stmt = apply_invoice_filters(select(Invoice), filters)
    if cursor:
        c_ts, c_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                Invoice.created_at < c_ts,
                (Invoice.created_at == c_ts) & (Invoice.id < c_id),
            )
        )
    stmt = stmt.order_by(desc(Invoice.created_at), desc(Invoice.id)).limit(limit + 1)
    rows = list((await db.scalars(stmt)).all())
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = _encode_cursor(items[-1].created_at, items[-1].id) if has_more and items else None
    return InvoiceListResponse(
        items=[invoice_to_summary(inv) for inv in items],
        next_cursor=next_cursor,
    )


@router.get("/{invoice_id}", response_model=InvoiceDetailResponse)
async def get_invoice(
    invoice_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> InvoiceDetailResponse:
    inv = await _load_invoice_full(db, invoice_id)
    return invoice_to_detail(inv)


@router.patch("/{invoice_id}", response_model=InvoiceDetailResponse)
async def patch_invoice(
    invoice_id: UUID,
    payload: InvoicePatchRequest,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> InvoiceDetailResponse:
    inv = await _load_invoice_full(db, invoice_id)
    if not payload.corrections and payload.line_items is None:
        raise ValidationError("No corrections or line_items provided")

    meta = dict(inv.field_meta or {})

    for corr in payload.corrections:
        parsed = _parse_field_value(corr.field, corr.value)
        old_val = getattr(inv, corr.field)
        old_str = str(old_val) if old_val is not None else None
        new_str = str(parsed) if parsed is not None else None

        setattr(inv, corr.field, parsed)
        if corr.field == "supplier_name":
            inv.supplier_norm = normalize_supplier(parsed) if parsed else None
        elif corr.field == "invoice_number":
            inv.invoice_number_norm = normalize_invoice_number(parsed) if parsed else None

        existing_meta = dict(meta.get(corr.field) or {})
        existing_meta["method"] = "manual"
        existing_meta["grounded"] = True
        existing_meta["confidence"] = 1.0
        meta[corr.field] = existing_meta

        db.add(
            Correction(
                invoice_id=inv.id,
                field=corr.field,
                old_value=old_str,
                new_value=new_str,
                reason=corr.reason,
                corrected_by=payload.corrected_by,
            )
        )

    if payload.line_items is not None:
        old_count = len(inv.line_items)
        inv.line_items.clear()
        await db.flush()
        for li in payload.line_items:
            inv.line_items.append(
                InvoiceLineItem(
                    invoice_id=inv.id,
                    line_no=li.line_no,
                    description=li.description,
                    quantity=li.quantity,
                    unit_price=li.unit_price,
                    amount=li.amount,
                    tax_rate=li.tax_rate,
                    meta=li.meta,
                )
            )
        meta["line_items"] = {"method": "manual", "grounded": True, "confidence": 1.0}
        db.add(
            Correction(
                invoice_id=inv.id,
                field="line_items",
                old_value=f"{old_count} items",
                new_value=f"{len(payload.line_items)} items",
                reason="Line items updated",
                corrected_by=payload.corrected_by,
            )
        )

    inv.field_meta = meta
    await _revalidate_invoice(db, inv, settings)
    await db.commit()
    refreshed = await _load_invoice_full(db, invoice_id)
    return invoice_to_detail(refreshed)


@router.post("/{invoice_id}/review", response_model=InvoiceDetailResponse)
async def review_invoice(
    invoice_id: UUID,
    payload: ReviewDecisionRequest,
    db: AsyncSession = Depends(get_db),
) -> InvoiceDetailResponse:
    inv = await _load_invoice_full(db, invoice_id)
    if payload.decision == "approve":
        unresolved_errors = [
            iss for iss in inv.issues if not iss.resolved and iss.severity == IssueSeverity.ERROR
        ]
        if unresolved_errors:
            if not payload.override or not payload.note.strip():
                raise ConflictError(
                    "Cannot approve invoice with unresolved error issues "
                    "without override=true and a note"
                )
            for iss in unresolved_errors:
                iss.resolved = True
            db.add(
                Correction(
                    invoice_id=inv.id,
                    field="review_status",
                    old_value=inv.review_status.value,
                    new_value=ReviewStatus.REVIEWED.value,
                    reason=f"Override approval: {payload.note.strip()}",
                    corrected_by="reviewer",
                )
            )
        inv.review_status = ReviewStatus.REVIEWED
    else:
        inv.review_status = ReviewStatus.REJECTED
        if payload.note.strip():
            db.add(
                Correction(
                    invoice_id=inv.id,
                    field="review_status",
                    old_value=inv.review_status.value,
                    new_value=ReviewStatus.REJECTED.value,
                    reason=payload.note.strip(),
                    corrected_by="reviewer",
                )
            )

    await db.commit()
    refreshed = await _load_invoice_full(db, invoice_id)
    return invoice_to_detail(refreshed)


@router.post("/{invoice_id}/revalidate", response_model=InvoiceDetailResponse)
async def revalidate_invoice(
    invoice_id: UUID,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> InvoiceDetailResponse:
    inv = await _load_invoice_full(db, invoice_id)
    await _revalidate_invoice(db, inv, settings)
    await db.commit()
    refreshed = await _load_invoice_full(db, invoice_id)
    return invoice_to_detail(refreshed)


@router.get("/{invoice_id}/corrections", response_model=CorrectionsListResponse)
async def list_corrections(
    invoice_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> CorrectionsListResponse:
    inv = await db.get(Invoice, invoice_id)
    if inv is None:
        raise NotFoundError("Invoice not found")
    rows = list(
        (
            await db.scalars(
                select(Correction)
                .where(Correction.invoice_id == invoice_id)
                .order_by(desc(Correction.corrected_at))
            )
        ).all()
    )
    return CorrectionsListResponse(
        items=[
            CorrectionResponse(
                id=c.id,
                field=c.field,
                old_value=c.old_value,
                new_value=c.new_value,
                reason=c.reason,
                corrected_by=c.corrected_by,
                corrected_at=c.corrected_at,
            )
            for c in rows
        ]
    )
