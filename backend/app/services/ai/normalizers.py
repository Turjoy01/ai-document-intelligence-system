import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

from dateutil import parser as dateutil_parser

_BENGALI_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_CURRENCY_TOKEN_RE = re.compile(
    r"(US\$|CA\$|AU\$|TK\.?|BDT|USD|EUR|GBP|INR|JPY|CHF|CAD|AUD|RS\.?|[$€£¥৳₹])",
    re.IGNORECASE,
)

_LEGAL_SUFFIXES = frozenset({"ltd", "limited", "inc", "llc", "pvt", "co", "corp"})

_CURRENCY_MAP: dict[str, str] = {
    "BDT": "BDT",
    "৳": "BDT",
    "TK": "BDT",
    "TK.": "BDT",
    "TAKA": "BDT",
    "USD": "USD",
    "US$": "USD",
    "$": "USD",
    "EUR": "EUR",
    "€": "EUR",
    "GBP": "GBP",
    "£": "GBP",
    "INR": "INR",
    "₹": "INR",
    "RS": "INR",
    "RS.": "INR",
    "JPY": "JPY",
    "¥": "JPY",
    "CAD": "CAD",
    "CA$": "CAD",
    "AUD": "AUD",
    "AU$": "AUD",
    "CHF": "CHF",
}

_ISO_DATE_RE = re.compile(r"^\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s*$")
_SLASH_DATE_RE = re.compile(r"^\s*(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\s*$")


def translate_bengali_digits(text: str) -> str:
    return text.translate(_BENGALI_DIGITS)


def normalize_currency(raw: str | None) -> str | None:
    """Map currency symbol/word/code to ISO 4217 code, or None if unknown."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    upper = cleaned.upper()
    if upper in _CURRENCY_MAP:
        return _CURRENCY_MAP[upper]
    if cleaned in _CURRENCY_MAP:
        return _CURRENCY_MAP[cleaned]
    if upper in {"BDT", "USD", "EUR", "GBP", "INR", "JPY", "CAD", "AUD", "CHF", "SGD", "AED"}:
        return upper
    return None


def parse_money(raw: str | None) -> tuple[Decimal | None, str | None]:
    """Parse locale-aware money string (incl. Bengali digits) to (Decimal, currency)."""
    if raw is None:
        return None, None
    s = translate_bengali_digits(raw).strip()
    if not s:
        return None, None

    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative = True
        s = s[1:-1].strip()

    detected_curr: str | None = None
    m_curr = _CURRENCY_TOKEN_RE.search(s)
    if m_curr:
        detected_curr = normalize_currency(m_curr.group(1))
    s = _CURRENCY_TOKEN_RE.sub("", s).strip()
    s = s.replace("\u00a0", "").replace(" ", "")
    if not s:
        return None, detected_curr

    if s.startswith("-"):
        negative = not negative
        s = s[1:]
    elif s.startswith("+"):
        s = s[1:]

    if not s or not re.fullmatch(r"[0-9.,]+", s):
        return None, None

    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            s = f"{parts[0]}.{parts[1]}"
        else:
            s = s.replace(",", "")
    elif s.count(".") > 1:
        parts = s.split(".")
        s = "".join(parts[:-1]) + "." + parts[-1] if len(parts[-1]) in (1, 2) else "".join(parts)

    try:
        val = Decimal(s)
    except InvalidOperation:
        return None, None

    if negative and val != 0:
        val = -val
    return val, detected_curr


def parse_date(raw: str | None, *, dayfirst_hint: bool = False) -> tuple[date | None, bool]:
    """Parse date with ISO preference; returns (date, is_ambiguous)."""
    if raw is None:
        return None, False
    s = translate_bengali_digits(raw).strip()
    if not s:
        return None, False

    iso_m = _ISO_DATE_RE.match(s)
    if iso_m:
        try:
            return date(int(iso_m.group(1)), int(iso_m.group(2)), int(iso_m.group(3))), False
        except ValueError:
            return None, False

    slash_m = _SLASH_DATE_RE.match(s)
    if slash_m:
        a, b, c = int(slash_m.group(1)), int(slash_m.group(2)), int(slash_m.group(3))
        if c < 100:
            c += 2000
        if a <= 12 and b <= 12 and a != b:
            if not dayfirst_hint:
                return None, True
            try:
                return date(c, b, a), False
            except ValueError:
                return None, False
        dayfirst = a > 12 or dayfirst_hint
        try:
            return (date(c, b, a) if dayfirst else date(c, a, b)), False
        except ValueError:
            return None, False

    try:
        parsed = dateutil_parser.parse(s, fuzzy=False, dayfirst=dayfirst_hint)
        return parsed.date(), False
    except (ValueError, OverflowError):
        return None, False


def normalize_supplier(name: str | None) -> str | None:
    """Normalize supplier name per docs/03 §3."""
    if name is None:
        return None
    s = unicodedata.normalize("NFKC", name).lower()
    s = re.sub(r"[^\w\s]", " ", s)
    tokens = [t for t in s.split() if t and t not in _LEGAL_SUFFIXES]
    norm = " ".join(tokens).strip()
    return norm or None


def normalize_invoice_number(num: str | None) -> str | None:
    """Normalize invoice number per docs/03 §3."""
    if num is None:
        return None
    s = unicodedata.normalize("NFKC", num).upper()
    s = re.sub(r"[\s#\-/]+", "", s)
    s = re.sub(r"[^A-Z0-9]", "", s)
    if not s:
        return None
    if s.isdigit():
        return s.lstrip("0") or s
    m = re.fullmatch(r"([A-Z]+)(0+)([1-9A-Z][A-Z0-9]*)", s)
    if m:
        return f"{m.group(1)}{m.group(3)}"
    return s
