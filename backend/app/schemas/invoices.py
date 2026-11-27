from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.db.models import IssueSeverity, ReviewStatus


class InvoiceSummary(BaseModel):
    id: UUID
    document_id: UUID
    span_index: int
    page_start: int | None
    page_end: int | None
    sheet_name: str | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    supplier_name: str | None
    customer_name: str | None
    currency: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    discount: Decimal | None
    other_charges: Decimal | None
    total: Decimal | None
    extraction_method: str
    overall_confidence: Decimal | None
    review_status: ReviewStatus
    segmentation_uncertain: bool
    created_at: datetime
    updated_at: datetime


class LineItemResponse(BaseModel):
    id: UUID
    line_no: int
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    tax_rate: Decimal | None
    meta: dict[str, Any]


class ValidationIssueResponse(BaseModel):
    id: UUID
    rule_code: str
    severity: IssueSeverity
    field: str | None
    message: str
    expected: str | None
    actual: str | None
    resolved: bool
    created_at: datetime


class CorrectionResponse(BaseModel):
    id: UUID
    field: str
    old_value: str | None
    new_value: str | None
    reason: str | None
    corrected_by: str
    corrected_at: datetime


class InvoiceDetailResponse(InvoiceSummary):
    invoice_number_norm: str | None
    supplier_norm: str | None
    field_meta: dict[str, Any]
    line_items: list[LineItemResponse]
    issues: list[ValidationIssueResponse]
    corrections: list[CorrectionResponse]


class InvoiceListResponse(BaseModel):
    items: list[InvoiceSummary]
    next_cursor: str | None = None


class FieldCorrectionInput(BaseModel):
    field: str = Field(min_length=1, max_length=64)
    value: str | None = None
    reason: str | None = Field(default=None, max_length=500)


class LineItemInput(BaseModel):
    line_no: int = Field(ge=1)
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None
    tax_rate: Decimal | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class InvoicePatchRequest(BaseModel):
    corrections: list[FieldCorrectionInput] = Field(default_factory=list)
    line_items: list[LineItemInput] | None = None
    corrected_by: str = Field(default="operator", min_length=1, max_length=100)


class ReviewDecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=1000)
    override: bool = False


class CorrectionsListResponse(BaseModel):
    items: list[CorrectionResponse]


class ReviewQueueItem(BaseModel):
    invoice: InvoiceSummary
    max_severity: IssueSeverity | None
    unresolved_issue_count: int


class ReviewQueueResponse(BaseModel):
    items: list[ReviewQueueItem]
    next_cursor: str | None = None
