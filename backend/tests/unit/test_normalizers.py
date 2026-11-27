from datetime import date
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from app.services.ai.normalizers import (
    normalize_currency,
    normalize_invoice_number,
    normalize_supplier,
    parse_date,
    parse_money,
)


@given(
    st.decimals(
        min_value=Decimal("-999999.99"),
        max_value=Decimal("999999.99"),
        places=2,
        allow_nan=False,
        allow_infinity=False,
    )
)
def test_money_round_trip_us_and_parentheses(val: Decimal) -> None:
    if val < 0:
        formatted = f"(${abs(val):,.2f})"
    else:
        formatted = f"${val:,.2f}"
    parsed, curr = parse_money(formatted)
    assert parsed == val
    assert curr == "USD"


def test_parse_money_locales_and_bengali() -> None:
    assert parse_money("৳ ১,২৩৪.৫০") == (Decimal("1234.50"), "BDT")
    assert parse_money("€ 1.234,50") == (Decimal("1234.50"), "EUR")
    assert parse_money("(500.00)") == (Decimal("-500.00"), None)
    assert parse_money("not-a-number") == (None, None)
    assert parse_money("") == (None, None)


def test_parse_date_policies() -> None:
    assert parse_date("2026-03-15") == (date(2026, 3, 15), False)
    assert parse_date("25/03/2026") == (date(2026, 3, 25), False)
    assert parse_date("03/04/2026") == (None, True)
    assert parse_date("03/04/2026", dayfirst_hint=True) == (date(2026, 4, 3), False)
    assert parse_date("15 Mar 2026") == (date(2026, 3, 15), False)


def test_normalize_keys_and_currency() -> None:
    assert normalize_currency("৳") == "BDT"
    assert normalize_currency("Tk") == "BDT"
    assert normalize_currency("eur") == "EUR"
    assert normalize_currency("XYZ") is None

    assert normalize_supplier("ABC Trading Pvt. Ltd.") == "abc trading"
    assert normalize_supplier("  ACME, Inc.  ") == "acme"

    assert normalize_invoice_number("inv-001024") == "INV1024"
    assert normalize_invoice_number("0000") == "0000"
    assert normalize_invoice_number(" # 2026/0042 ") == "20260042"
