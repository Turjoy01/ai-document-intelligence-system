from datetime import timedelta
from decimal import Decimal
from typing import Any

from app.db.models import Invoice, IssueSeverity
from app.services.validation.types import Rule, RuleIssue, ValidationContext

_ISO_CURRENCIES = frozenset(
    {
        "USD", "EUR", "GBP", "BDT", "INR", "CAD", "AUD", "JPY", "CNY", "SGD",
        "AED", "SAR", "CHF", "MYR", "THB", "PKR", "LKR", "NPR", "HKD", "NZD",
        "SEK", "NOK", "DKK", "KRW", "ZAR", "BRL", "MXN", "TRY", "IDR", "PHP",
    }
)
_REQUIRED_ERROR_FIELDS = ("invoice_number", "invoice_date", "supplier_name", "total")
_REQUIRED_WARN_FIELDS = ("customer_name", "currency")
_MONEY_FIELDS = ("subtotal", "tax", "discount", "other_charges", "total")


def _q(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.0001"))


class MissingRequiredFieldRule:
    rule_code = "MISSING_REQUIRED_FIELD"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        issues: list[RuleIssue] = []
        for fname in _REQUIRED_ERROR_FIELDS:
            val = getattr(invoice, fname, None)
            if val is None or (isinstance(val, str) and not val.strip()):
                issues.append(
                    RuleIssue(
                        rule_code=self.rule_code,
                        severity=IssueSeverity.ERROR,
                        field=fname,
                        message=f"Required field '{fname}' is missing",
                        expected="non-null",
                        actual="null",
                    )
                )
        for fname in _REQUIRED_WARN_FIELDS:
            val = getattr(invoice, fname, None)
            if val is None or (isinstance(val, str) and not val.strip()):
                issues.append(
                    RuleIssue(
                        rule_code=self.rule_code,
                        severity=IssueSeverity.WARNING,
                        field=fname,
                        message=f"Recommended field '{fname}' is missing",
                        expected="non-null",
                        actual="null",
                    )
                )
        return issues


class InvalidNumberRule:
    rule_code = "INVALID_NUMBER"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        issues: list[RuleIssue] = []
        meta: dict[str, Any] = invoice.field_meta or {}
        for fname in _MONEY_FIELDS:
            entry = meta.get(fname)
            if isinstance(entry, dict) and entry.get("parse_error") == "INVALID_NUMBER":
                issues.append(
                    RuleIssue(
                        rule_code=self.rule_code,
                        severity=IssueSeverity.ERROR,
                        field=fname,
                        message=f"Numeric field '{fname}' could not be parsed",
                        expected="valid decimal",
                        actual=str(entry.get("raw") or "unparsable"),
                    )
                )
        return issues


class NegativeAmountRule:
    rule_code = "NEGATIVE_AMOUNT"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        issues: list[RuleIssue] = []
        raw_out = invoice.raw_llm_output or {}
        notes = str(raw_out.get("extraction", {}).get("document_notes", "")).lower()
        inv_num = (invoice.invoice_number or "").lower()
        is_credit = "credit" in notes or "cr" in inv_num

        for fname in _MONEY_FIELDS:
            val: Decimal | None = getattr(invoice, fname, None)
            if val is not None and val < Decimal("0"):
                sev = (
                    IssueSeverity.ERROR
                    if fname == "total" and not is_credit
                    else IssueSeverity.WARNING
                )
                issues.append(
                    RuleIssue(
                        rule_code=self.rule_code,
                        severity=sev,
                        field=fname,
                        message=f"Field '{fname}' is negative ({val})",
                        expected=">= 0",
                        actual=str(_q(val)),
                    )
                )
        return issues


class InvalidDateRule:
    rule_code = "INVALID_DATE"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        meta: dict[str, Any] = invoice.field_meta or {}
        entry = meta.get("invoice_date")
        if (
            invoice.invoice_date is None
            and isinstance(entry, dict)
            and entry.get("raw")
            and entry.get("parse_error") == "INVALID_DATE"
        ):
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.ERROR,
                    field="invoice_date",
                    message="Invoice date is unparsable or ambiguous",
                    expected="YYYY-MM-DD",
                    actual=str(entry.get("raw")),
                )
            ]
        return []


class DateInFutureRule:
    rule_code = "DATE_IN_FUTURE"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        limit = ctx.today + timedelta(days=1)
        if invoice.invoice_date is not None and invoice.invoice_date > limit:
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.WARNING,
                    field="invoice_date",
                    message=f"Invoice date {invoice.invoice_date.isoformat()} is in the future",
                    expected=f"<= {(ctx.today + timedelta(days=1)).isoformat()}",
                    actual=invoice.invoice_date.isoformat(),
                )
            ]
        return []


class DueBeforeInvoiceRule:
    rule_code = "DUE_BEFORE_INVOICE"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        if (
            invoice.invoice_date is not None
            and invoice.due_date is not None
            and invoice.due_date < invoice.invoice_date
        ):
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.WARNING,
                    field="due_date",
                    message="Due date precedes invoice date",
                    expected=f">= {invoice.invoice_date.isoformat()}",
                    actual=invoice.due_date.isoformat(),
                )
            ]
        return []


class InvalidCurrencyRule:
    rule_code = "INVALID_CURRENCY"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        if invoice.currency is None:
            return []
        code = invoice.currency.strip().upper()
        if len(code) != 3 or code not in _ISO_CURRENCIES:
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.ERROR,
                    field="currency",
                    message=f"Currency '{invoice.currency}' is not a supported ISO-4217 code",
                    expected="ISO-4217 code",
                    actual=invoice.currency,
                )
            ]
        return []


class LineAmountMismatchRule:
    rule_code = "LINE_AMOUNT_MISMATCH"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        issues: list[RuleIssue] = []
        for item in invoice.line_items or []:
            if item.quantity is None or item.unit_price is None or item.amount is None:
                continue
            expected = _q(item.quantity * item.unit_price)
            actual = _q(item.amount)
            if abs(expected - actual) > ctx.abs_tol:
                issues.append(
                    RuleIssue(
                        rule_code=self.rule_code,
                        severity=IssueSeverity.ERROR,
                        field=f"line_items[{item.line_no}].amount",
                        message=(
                            f"Line {item.line_no}: quantity ({item.quantity}) * "
                            f"unit_price ({item.unit_price}) != amount ({actual})"
                        ),
                        expected=str(expected),
                        actual=str(actual),
                    )
                )
        return issues


class SubtotalMismatchRule:
    rule_code = "SUBTOTAL_MISMATCH"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        items = [it for it in (invoice.line_items or []) if it.amount is not None]
        if not items or invoice.subtotal is None:
            return []
        expected = _q(sum((it.amount for it in items if it.amount is not None), Decimal("0")))
        actual = _q(invoice.subtotal)
        tol = ctx.abs_tol * max(1, len(items))
        if abs(expected - actual) > tol:
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.ERROR,
                    field="subtotal",
                    message=f"Sum of line items ({expected}) != subtotal ({actual})",
                    expected=str(expected),
                    actual=str(actual),
                )
            ]
        return []


class TotalMismatchRule:
    rule_code = "TOTAL_MISMATCH"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        if invoice.subtotal is None or invoice.total is None:
            return []
        expected = _q(
            invoice.subtotal
            + (invoice.tax or Decimal("0"))
            - (invoice.discount or Decimal("0"))
            + (invoice.other_charges or Decimal("0"))
        )
        actual = _q(invoice.total)
        if abs(expected - actual) > ctx.abs_tol:
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.ERROR,
                    field="total",
                    message=f"Computed total ({expected}) != stated total ({actual})",
                    expected=str(expected),
                    actual=str(actual),
                )
            ]
        return []


class TaxRateImplausibleRule:
    rule_code = "TAX_RATE_IMPLAUSIBLE"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        if invoice.subtotal is None or invoice.tax is None or invoice.subtotal <= Decimal("0"):
            return []
        rate = invoice.tax / invoice.subtotal
        if rate < Decimal("0") or rate > ctx.max_tax_rate:
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.WARNING,
                    field="tax",
                    message=f"Effective tax rate {rate:.4f} outside [0, {ctx.max_tax_rate}]",
                    expected=f"[0, {ctx.max_tax_rate}]",
                    actual=f"{rate:.4f}",
                )
            ]
        return []


class NoLineItemsRule:
    rule_code = "NO_LINE_ITEMS"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        if not invoice.line_items:
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.WARNING,
                    field="line_items",
                    message="No line items were extracted",
                )
            ]
        return []


class DuplicateInvoiceRule:
    rule_code = "DUPLICATE_INVOICE"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        issues: list[RuleIssue] = []
        if ctx.exact_duplicate_ids:
            ids_str = ", ".join(str(i) for i in ctx.exact_duplicate_ids[:5])
            issues.append(
                RuleIssue(
                    rule_code="DUPLICATE_INVOICE",
                    severity=IssueSeverity.ERROR,
                    field="invoice_number",
                    message=f"Duplicate invoice matching existing record(s): {ids_str}",
                    expected="unique (supplier_norm, invoice_number_norm)",
                    actual=f"{invoice.supplier_norm}|{invoice.invoice_number_norm}",
                )
            )
        if ctx.possible_duplicate_ids:
            ids_str = ", ".join(str(i) for i in ctx.possible_duplicate_ids[:5])
            issues.append(
                RuleIssue(
                    rule_code="POSSIBLE_DUPLICATE",
                    severity=IssueSeverity.WARNING,
                    field="invoice_number",
                    message=f"Possible duplicate (same supplier, date, total): {ids_str}",
                )
            )
        return issues


class LowConfidenceRule:
    rule_code = "LOW_CONFIDENCE"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        issues: list[RuleIssue] = []
        meta: dict[str, Any] = invoice.field_meta or {}
        for fname in _REQUIRED_ERROR_FIELDS:
            entry = meta.get(fname)
            if isinstance(entry, dict):
                conf = entry.get("confidence")
                if (
                    isinstance(conf, (int, float))
                    and conf < 0.6
                    and getattr(invoice, fname) is not None
                ):
                    issues.append(
                        RuleIssue(
                            rule_code=self.rule_code,
                            severity=IssueSeverity.WARNING,
                            field=fname,
                            message=f"Low extraction confidence ({conf:.2f}) on '{fname}'",
                            expected=">= 0.60",
                            actual=f"{conf:.2f}",
                        )
                    )
        return issues


class OcrLowQualityRule:
    rule_code = "OCR_LOW_QUALITY"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        if ctx.min_ocr_confidence is not None and ctx.min_ocr_confidence < Decimal("60"):
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.WARNING,
                    field=None,
                    message=f"Low OCR page confidence ({ctx.min_ocr_confidence:.1f})",
                    expected=">= 60",
                    actual=f"{ctx.min_ocr_confidence:.1f}",
                )
            ]
        return []


class SegmentationUncertainRule:
    rule_code = "SEGMENTATION_UNCERTAIN"

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]:
        if invoice.segmentation_uncertain:
            return [
                RuleIssue(
                    rule_code=self.rule_code,
                    severity=IssueSeverity.WARNING,
                    field=None,
                    message="Invoice boundary segmentation was uncertain",
                )
            ]
        return []


DEFAULT_RULES: tuple[Rule, ...] = (
    MissingRequiredFieldRule(),
    InvalidNumberRule(),
    NegativeAmountRule(),
    InvalidDateRule(),
    DateInFutureRule(),
    DueBeforeInvoiceRule(),
    InvalidCurrencyRule(),
    LineAmountMismatchRule(),
    SubtotalMismatchRule(),
    TotalMismatchRule(),
    TaxRateImplausibleRule(),
    NoLineItemsRule(),
    DuplicateInvoiceRule(),
    LowConfidenceRule(),
    OcrLowQualityRule(),
    SegmentationUncertainRule(),
)
