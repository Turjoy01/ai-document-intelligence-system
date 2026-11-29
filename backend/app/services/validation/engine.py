from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Executable, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import (
    DocStatus,
    Document,
    DocumentPage,
    Invoice,
    IssueSeverity,
    ReviewStatus,
    ValidationIssue,
)
from app.services.validation.rules import DEFAULT_RULES
from app.services.validation.types import Rule, RuleIssue, ValidationContext

_EXTERNAL_RULE_CODES = frozenset(
    {"EVIDENCE_NOT_FOUND", "SPREADSHEET_MISMATCH", "CROSS_DOC_MISMATCH"}
)
_REQUIRED_FIELDS = ("invoice_number", "invoice_date", "supplier_name", "total")


def validate_invoice(
    invoice: Invoice,
    ctx: ValidationContext,
    rules: tuple[Rule, ...] = DEFAULT_RULES,
) -> list[RuleIssue]:
    issues: list[RuleIssue] = []
    for rule in rules:
        issues.extend(rule.check(invoice, ctx))
    return issues


def compute_review_status(
    invoice: Invoice,
    issues: list[ValidationIssue] | list[RuleIssue],
    threshold: float,
) -> ReviewStatus:
    if invoice.review_status == ReviewStatus.REJECTED:
        return ReviewStatus.REJECTED

    has_unresolved_error = False
    for iss in issues:
        resolved = getattr(iss, "resolved", False)
        if not resolved and iss.severity == IssueSeverity.ERROR:
            has_unresolved_error = True
            break

    missing_required = any(getattr(invoice, f, None) is None for f in _REQUIRED_FIELDS)
    low_conf = invoice.overall_confidence is None or float(invoice.overall_confidence) < threshold
    if has_unresolved_error or missing_required or low_conf or invoice.segmentation_uncertain:
        return ReviewStatus.NEEDS_REVIEW
    return ReviewStatus.AUTO_OK


def _aggregate_doc_status(
    review_statuses: list[ReviewStatus],
    issue_count: int,
) -> DocStatus:
    if any(st == ReviewStatus.NEEDS_REVIEW for st in review_statuses):
        return DocStatus.NEEDS_REVIEW
    if issue_count > 0:
        return DocStatus.COMPLETED_WITH_ISSUES
    return DocStatus.COMPLETED


def _build_ctx_fields(
    inv: Invoice,
    settings: Settings,
    exact_dups: list[UUID],
    possible_dups: list[UUID],
    min_ocr_conf: Decimal | None,
) -> ValidationContext:
    return ValidationContext(
        abs_tol=settings.abs_tol,
        max_tax_rate=settings.max_tax_rate,
        exact_duplicate_ids=exact_dups,
        possible_duplicate_ids=possible_dups,
        min_ocr_confidence=min_ocr_conf,
    )


async def _scalars_list(db: AsyncSession, stmt: Executable) -> list[Any]:
    res = await db.scalars(stmt)
    rows = res.all()
    return list(rows) if isinstance(rows, (list, tuple)) else []


async def revalidate_invoice_async(
    db: AsyncSession,
    inv: Invoice,
    settings: Settings,
) -> list[ValidationIssue]:
    exact_dups: list[UUID] = []
    if inv.supplier_norm and inv.invoice_number_norm:
        exact_dups = [
            x
            for x in await _scalars_list(
                db,
                select(Invoice.id).where(
                    Invoice.id != inv.id,
                    Invoice.supplier_norm == inv.supplier_norm,
                    Invoice.invoice_number_norm == inv.invoice_number_norm,
                ),
            )
            if isinstance(x, UUID)
        ]

    possible_dups: list[UUID] = []
    if inv.supplier_norm and inv.total is not None and inv.invoice_date is not None:
        possible_dups = [
            x
            for x in await _scalars_list(
                db,
                select(Invoice.id).where(
                    Invoice.id != inv.id,
                    Invoice.supplier_norm == inv.supplier_norm,
                    Invoice.invoice_date == inv.invoice_date,
                    Invoice.total == inv.total,
                    Invoice.invoice_number_norm != inv.invoice_number_norm,
                ),
            )
            if isinstance(x, UUID)
        ]

    min_ocr: Decimal | None = None
    if inv.page_start is not None and inv.page_end is not None:
        raw_min = await db.scalar(
            select(func.min(DocumentPage.ocr_confidence)).where(
                DocumentPage.document_id == inv.document_id,
                DocumentPage.page_number >= inv.page_start,
                DocumentPage.page_number <= inv.page_end,
            )
        )
        if isinstance(raw_min, Decimal):
            min_ocr = raw_min

    ctx = _build_ctx_fields(inv, settings, exact_dups, possible_dups, min_ocr)
    rule_issues = validate_invoice(inv, ctx)

    await db.execute(
        delete(ValidationIssue).where(
            ValidationIssue.invoice_id == inv.id,
            ValidationIssue.rule_code.notin_(_EXTERNAL_RULE_CODES),
        )
    )
    for ri in rule_issues:
        db.add(
            ValidationIssue(
                document_id=inv.document_id,
                invoice_id=inv.id,
                rule_code=ri.rule_code,
                severity=ri.severity,
                field=ri.field,
                message=ri.message,
                expected=ri.expected,
                actual=ri.actual,
            )
        )
    await db.flush()

    all_issues = [
        x
        for x in await _scalars_list(
            db, select(ValidationIssue).where(ValidationIssue.invoice_id == inv.id)
        )
        if isinstance(x, ValidationIssue)
    ]
    inv.review_status = compute_review_status(inv, all_issues, settings.review_conf_threshold)

    doc = await db.get(Document, inv.document_id)
    if doc is not None and doc.status != DocStatus.FAILED:
        inv_statuses = [
            x
            for x in await _scalars_list(
                db, select(Invoice.review_status).where(Invoice.document_id == inv.document_id)
            )
            if isinstance(x, ReviewStatus)
        ]
        unresolved = (
            await db.scalar(
                select(func.count())
                .select_from(ValidationIssue)
                .where(
                    ValidationIssue.document_id == inv.document_id,
                    ValidationIssue.resolved.is_(False),
                )
            )
            or 0
        )
        if isinstance(unresolved, int):
            doc.status = _aggregate_doc_status(inv_statuses, unresolved)
    return all_issues


def revalidate_invoice_sync(
    db: Session,
    inv: Invoice,
    settings: Settings,
) -> list[ValidationIssue]:
    exact_dups: list[UUID] = []
    if inv.supplier_norm and inv.invoice_number_norm:
        exact_dups = list(
            db.scalars(
                select(Invoice.id).where(
                    Invoice.id != inv.id,
                    Invoice.supplier_norm == inv.supplier_norm,
                    Invoice.invoice_number_norm == inv.invoice_number_norm,
                )
            ).all()
        )

    possible_dups: list[UUID] = []
    if inv.supplier_norm and inv.total is not None and inv.invoice_date is not None:
        possible_dups = list(
            db.scalars(
                select(Invoice.id).where(
                    Invoice.id != inv.id,
                    Invoice.supplier_norm == inv.supplier_norm,
                    Invoice.invoice_date == inv.invoice_date,
                    Invoice.total == inv.total,
                    Invoice.invoice_number_norm != inv.invoice_number_norm,
                )
            ).all()
        )

    min_ocr: Decimal | None = None
    if inv.page_start is not None and inv.page_end is not None:
        min_ocr = db.scalar(
            select(func.min(DocumentPage.ocr_confidence)).where(
                DocumentPage.document_id == inv.document_id,
                DocumentPage.page_number >= inv.page_start,
                DocumentPage.page_number <= inv.page_end,
            )
        )

    ctx = _build_ctx_fields(inv, settings, exact_dups, possible_dups, min_ocr)
    rule_issues = validate_invoice(inv, ctx)

    db.execute(
        delete(ValidationIssue).where(
            ValidationIssue.invoice_id == inv.id,
            ValidationIssue.rule_code.notin_(_EXTERNAL_RULE_CODES),
        )
    )
    for ri in rule_issues:
        db.add(
            ValidationIssue(
                document_id=inv.document_id,
                invoice_id=inv.id,
                rule_code=ri.rule_code,
                severity=ri.severity,
                field=ri.field,
                message=ri.message,
                expected=ri.expected,
                actual=ri.actual,
            )
        )
    db.flush()

    all_issues = list(
        db.scalars(select(ValidationIssue).where(ValidationIssue.invoice_id == inv.id)).all()
    )
    inv.review_status = compute_review_status(inv, all_issues, settings.review_conf_threshold)
    return all_issues
