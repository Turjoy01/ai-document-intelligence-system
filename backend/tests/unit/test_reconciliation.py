import uuid
from datetime import date
from decimal import Decimal

from app.db.models import Invoice, InvoiceLineItem
from app.services.reconciliation import group_reconcile_results, reconcile_invoice_sets


def _inv(
    *,
    supplier_norm: str = "acme",
    invoice_number_norm: str = "INV100",
    invoice_date: date = date(2026, 3, 1),
    currency: str = "USD",
    subtotal: Decimal = Decimal("100.00"),
    tax: Decimal = Decimal("10.00"),
    total: Decimal = Decimal("110.00"),
    lines: list[tuple[str, Decimal]] | None = None,
) -> Invoice:
    inv_id = uuid.uuid4()
    line_objs = [
        InvoiceLineItem(line_no=i + 1, description=desc, amount=amt)
        for i, (desc, amt) in enumerate(lines or [])
    ]
    return Invoice(
        id=inv_id,
        document_id=uuid.uuid4(),
        span_index=0,
        invoice_number=invoice_number_norm,
        invoice_number_norm=invoice_number_norm,
        invoice_date=invoice_date,
        supplier_name=supplier_norm,
        supplier_norm=supplier_norm,
        currency=currency,
        subtotal=subtotal,
        tax=tax,
        total=total,
        extraction_method="llm",
        line_items=line_objs,
    )


def test_reconcile_exact_and_within_tolerance() -> None:
    left = [_inv(total=Decimal("15000.00"), lines=[("Cloud Hosting", Decimal("100.00"))])]
    right = [_inv(total=Decimal("15000.01"), lines=[("Cloud Hosting Service", Decimal("100.00"))])]
    rows = reconcile_invoice_sets(
        left, right, comparison_type="pdf_to_excel", tolerance=Decimal("0.01")
    )
    assert all(r.status == "match" for r in rows)


def test_reconcile_mismatch_difference() -> None:
    left = [_inv(total=Decimal("15000.00"))]
    right = [_inv(total=Decimal("14500.00"))]
    rows = reconcile_invoice_sets(
        left, right, comparison_type="pdf_to_excel", tolerance=Decimal("0.01")
    )
    total_row = next(r for r in rows if r.field == "total")
    assert total_row.status == "mismatch"
    assert total_row.difference == Decimal("-500.0000")
    assert total_row.requires_review is True
    grouped = group_reconcile_results(rows)
    assert grouped["summary"]["mismatched"] == 1


def test_reconcile_missing_left_and_right() -> None:
    left = [_inv(invoice_number_norm="INV1")]
    right = [_inv(invoice_number_norm="INV2")]
    rows = reconcile_invoice_sets(left, right, comparison_type="pdf_to_pdf")
    statuses = {r.match_key: r.status for r in rows}
    assert statuses["acme|INV1"] == "missing_right"
    assert statuses["acme|INV2"] == "missing_left"


def test_reconcile_duplicate_key_and_currency_mismatch() -> None:
    left_dup = [_inv(invoice_number_norm="DUP1"), _inv(invoice_number_norm="DUP1")]
    right_dup = [_inv(invoice_number_norm="DUP1")]
    dup_rows = reconcile_invoice_sets(left_dup, right_dup, comparison_type="pdf_to_pdf")
    assert len(dup_rows) == 1
    assert dup_rows[0].field == "duplicate_key"
    assert dup_rows[0].requires_review is True

    cur_rows = reconcile_invoice_sets(
        [_inv(currency="USD", total=Decimal("100.00"))],
        [_inv(currency="EUR", total=Decimal("90.00"))],
        comparison_type="pdf_to_pdf",
    )
    fields = {r.field for r in cur_rows}
    assert "currency" in fields
    assert "total" not in fields
