from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from app.db.models import Invoice, IssueSeverity


@dataclass(frozen=True, slots=True)
class RuleIssue:
    rule_code: str
    severity: IssueSeverity
    field: str | None
    message: str
    expected: str | None = None
    actual: str | None = None


@dataclass(slots=True)
class ValidationContext:
    abs_tol: Decimal = Decimal("0.01")
    max_tax_rate: Decimal = Decimal("0.30")
    today: date = field(default_factory=date.today)
    exact_duplicate_ids: list[UUID] = field(default_factory=list)
    possible_duplicate_ids: list[UUID] = field(default_factory=list)
    min_ocr_confidence: Decimal | None = None


class Rule(Protocol):
    rule_code: str

    def check(self, invoice: Invoice, ctx: ValidationContext) -> list[RuleIssue]: ...
