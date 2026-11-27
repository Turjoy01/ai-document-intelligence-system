import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from app.db.models import IssueSeverity
from app.schemas.extraction import FieldValue
from app.services.ai.normalizers import translate_bengali_digits


def _norm_for_match(text: str) -> str:
    s = translate_bengali_digits(text).lower()
    return re.sub(r"\s+", " ", s).strip()


@dataclass(frozen=True, slots=True)
class GroundingResult:
    grounded: bool
    confidence_factor: float
    severity: IssueSeverity | None = None
    message: str | None = None


def verify_field_grounding(
    fv: FieldValue[str],
    page_texts: dict[int, str],
    *,
    is_total: bool = False,
) -> GroundingResult:
    """Verify field evidence snippet exists in source page text and contains raw value."""
    if fv.value is None:
        return GroundingResult(grounded=True, confidence_factor=1.0)

    sev = IssueSeverity.ERROR if is_total else IssueSeverity.WARNING
    if fv.evidence is None or not fv.evidence.snippet:
        return GroundingResult(
            grounded=False,
            confidence_factor=0.5,
            severity=sev,
            message="Missing evidence snippet",
        )

    snippet_norm = _norm_for_match(fv.evidence.snippet)
    raw_target = _norm_for_match(fv.raw or str(fv.value))
    raw_in_snippet = bool(raw_target and raw_target in snippet_norm)

    if not raw_in_snippet and raw_target:
        raw_digits = re.sub(r"[^a-z0-9]", "", raw_target)
        snip_digits = re.sub(r"[^a-z0-9]", "", snippet_norm)
        raw_in_snippet = bool(raw_digits and raw_digits in snip_digits)

    page_num = fv.evidence.page
    candidates = [page_texts[page_num]] if page_num in page_texts else list(page_texts.values())

    in_page = False
    for ptext in candidates:
        pnorm = _norm_for_match(ptext)
        if snippet_norm in pnorm or fuzz.partial_ratio(snippet_norm, pnorm) >= 90:
            in_page = True
            break

    if in_page and raw_in_snippet:
        return GroundingResult(grounded=True, confidence_factor=1.0)

    return GroundingResult(
        grounded=False,
        confidence_factor=0.5,
        severity=sev,
        message="Evidence snippet could not be grounded in source text",
    )
