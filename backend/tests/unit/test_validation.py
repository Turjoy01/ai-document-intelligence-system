import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.db.models import Invoice, InvoiceLineItem, IssueSeverity, ReviewStatus
from app.services.validation import ValidationContext, compute_review_status, validate_invoice
from app.services.validation.rules.catalog import (
    DateInFutureRule,
    DueBeforeInvoiceRule,
    DuplicateInvoiceRule,
    InvalidCurrencyRule,
    InvalidDateRule,
    InvalidNumberRule,
    LineAmountMismatchRule,
    MissingRequiredFieldRule,
    NegativeAmountRule,
    NoLineItemsRule,
    OcrLowQualityRule,
    SegmentationUncertainRule,
    SubtotalMismatchRule,
    TaxRateImplausibleRule,
    TotalMismatchRule,
)


def _inv(**kwargs: object) -> Invoice:
    defaults: dict[str, object] = {
        "id": uuid.uuid4(),
        "document_id": uuid.uuid4(),
        "span_index": 0,
        "invoice_number": "INV-100",
        "invoice_number_norm": "INV100",
        "invoice_date": date(2026, 3, 1),
        "due_date": date(2026, 3, 15),
        "supplier_name": "Acme Ltd",
        "supplier_norm": "acme",
        "customer_name": "Beta Corp",
        "currency": "USD",
        "subtotal": Decimal("100.00"),
        "tax": Decimal("10.00"),
        "discount": Decimal("0.00"),
        "other_charges": Decimal("0.00"),
        "total": Decimal("110.00"),
        "extraction_method": "llm",
        "overall_confidence": Decimal("0.95"),
        "review_status": ReviewStatus.AUTO_OK,
        "field_meta": {},
        "segmentation_uncertain": False,
        "line_items": [
            InvoiceLineItem(
                line_no=1,
                description="Widget",
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                amount=Decimal("100.00"),
            )
        ],
    }
    defaults.update(kwargs)
    return Invoice(**defaults)


@pytest.mark.parametrize(
    ("subtotal", "tax", "discount", "other", "total", "expect_fail"),
    [
        (
            Decimal("100.00"),
            Decimal("10.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("110.00"),
            False,
        ),
        (
            Decimal("0.10"),
            Decimal("0.20"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.30"),
            False,
        ),
        (
            Decimal("100.00"),
            Decimal("10.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("110.01"),
            False,
        ),
        (
            Decimal("100.00"),
            Decimal("10.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("110.02"),
            True,
        ),
        (
            Decimal("100.00"),
            Decimal("10.00"),
            Decimal("5.00"),
            Decimal("2.50"),
            Decimal("107.50"),
            False,
        ),
        (None, Decimal("10.00"), None, None, Decimal("110.00"), False),
    ],
)
def test_total_mismatch_rule(
    subtotal: Decimal | None,
    tax: Decimal | None,
    discount: Decimal | None,
    other: Decimal | None,
    total: Decimal | None,
    expect_fail: bool,
) -> None:
    inv = _inv(subtotal=subtotal, tax=tax, discount=discount, other_charges=other, total=total)
    issues = TotalMismatchRule().check(inv, ValidationContext())
    assert bool(issues) is expect_fail
    if expect_fail:
        assert issues[0].rule_code == "TOTAL_MISMATCH"
        assert issues[0].severity == IssueSeverity.ERROR


@pytest.mark.parametrize(
    ("qty", "price", "amount", "expect_fail"),
    [
        (Decimal("3"), Decimal("33.3333"), Decimal("100.00"), False),
        (Decimal("3"), Decimal("33.33"), Decimal("100.00"), False),
        (Decimal("2"), Decimal("50.00"), Decimal("100.05"), True),
    ],
)
def test_line_amount_mismatch(
    qty: Decimal, price: Decimal, amount: Decimal, expect_fail: bool
) -> None:
    inv = _inv(
        line_items=[InvoiceLineItem(line_no=1, quantity=qty, unit_price=price, amount=amount)]
    )
    issues = LineAmountMismatchRule().check(inv, ValidationContext())
    assert bool(issues) is expect_fail


def test_subtotal_mismatch_with_many_lines_rounding() -> None:
    lines = [
        InvoiceLineItem(line_no=i + 1, amount=Decimal("10.01"))
        for i in range(5)
    ]
    inv_ok = _inv(line_items=lines, subtotal=Decimal("50.05"))
    assert SubtotalMismatchRule().check(inv_ok, ValidationContext()) == []

    inv_bad = _inv(line_items=lines, subtotal=Decimal("55.00"))
    issues = SubtotalMismatchRule().check(inv_bad, ValidationContext())
    assert len(issues) == 1
    assert issues[0].rule_code == "SUBTOTAL_MISMATCH"


def test_missing_required_and_recommended_fields() -> None:
    inv = _inv(invoice_number=None, customer_name=None)
    issues = MissingRequiredFieldRule().check(inv, ValidationContext())
    codes = {(i.field, i.severity) for i in issues}
    assert ("invoice_number", IssueSeverity.ERROR) in codes
    assert ("customer_name", IssueSeverity.WARNING) in codes


def test_dates_currency_tax_negative_and_duplicates() -> None:
    ctx = ValidationContext(
        today=date(2026, 3, 1),
        exact_duplicate_ids=[uuid.uuid4()],
        possible_duplicate_ids=[uuid.uuid4()],
        min_ocr_confidence=Decimal("45.0"),
    )
    inv = _inv(
        invoice_date=date(2026, 3, 10),
        due_date=date(2026, 3, 5),
        currency="XYZ",
        subtotal=Decimal("100.00"),
        tax=Decimal("45.00"),
        total=Decimal("-10.00"),
        segmentation_uncertain=True,
        line_items=[],
        field_meta={"total": {"parse_error": "INVALID_NUMBER", "raw": "abc"}},
    )
    assert DateInFutureRule().check(inv, ctx)
    assert DueBeforeInvoiceRule().check(inv, ctx)
    assert InvalidCurrencyRule().check(inv, ctx)
    assert TaxRateImplausibleRule().check(inv, ctx)
    assert NegativeAmountRule().check(inv, ctx)[0].severity == IssueSeverity.ERROR
    assert InvalidNumberRule().check(inv, ctx)
    assert NoLineItemsRule().check(inv, ctx)
    assert OcrLowQualityRule().check(inv, ctx)
    assert SegmentationUncertainRule().check(inv, ctx)
    dup_codes = {i.rule_code for i in DuplicateInvoiceRule().check(inv, ctx)}
    assert dup_codes == {"DUPLICATE_INVOICE", "POSSIBLE_DUPLICATE"}


def test_invalid_date_rule() -> None:
    inv = _inv(
        invoice_date=None,
        field_meta={"invoice_date": {"raw": "03/04/2026", "parse_error": "INVALID_DATE"}},
    )
    issues = InvalidDateRule().check(inv, ValidationContext())
    assert len(issues) == 1
    assert issues[0].rule_code == "INVALID_DATE"


def test_review_status_policy_and_full_engine() -> None:
    inv = _inv(
        invoice_date=date.today() - timedelta(days=5),
        due_date=date.today() + timedelta(days=10),
    )
    issues = validate_invoice(inv, ValidationContext())
    assert issues == []
    assert compute_review_status(inv, issues, 0.80) == ReviewStatus.AUTO_OK

    inv_low_conf = _inv(overall_confidence=Decimal("0.75"))
    assert compute_review_status(inv_low_conf, [], 0.80) == ReviewStatus.NEEDS_REVIEW
