from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Evidence(BaseModel):
    page: int | None = None
    snippet: str | None = None
    sheet: str | None = None
    row: int | None = None


class FieldValue(BaseModel, Generic[T]):
    value: T | None = None
    raw: str | None = None
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    evidence: Evidence | None = None
    note: str | None = None


class LineItemExtraction(BaseModel):
    description: FieldValue[str]
    quantity: FieldValue[str]
    unit_price: FieldValue[str]
    amount: FieldValue[str]
    tax_rate: FieldValue[str] | None = None


class InvoiceExtraction(BaseModel):
    invoice_number: FieldValue[str]
    invoice_date: FieldValue[str]
    due_date: FieldValue[str] | None = None
    supplier_name: FieldValue[str]
    customer_name: FieldValue[str]
    currency: FieldValue[str]
    subtotal: FieldValue[str]
    tax: FieldValue[str]
    discount: FieldValue[str] | None = None
    other_charges: FieldValue[str] | None = None
    total: FieldValue[str]
    line_items: list[LineItemExtraction] = Field(default_factory=list)
    document_notes: list[str] = Field(default_factory=list)


class SegmentationDecision(BaseModel):
    is_new_invoice: bool
    reason: str


class ColumnMappingResult(BaseModel):
    mapping: dict[str, str | None]
    layout: Literal["row_per_invoice", "row_per_line"]
