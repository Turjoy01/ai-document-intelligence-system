from dataclasses import dataclass, field
from typing import Any

from app.db.models import PageSource


@dataclass(slots=True)
class ExtractedPage:
    page_number: int
    source: PageSource
    text: str
    char_count: int
    quality_score: float
    duration_ms: int
    sheet_name: str | None = None
    ocr_confidence: float | None = None
    warnings: list[str] = field(default_factory=list)
    structured_rows: list[dict[str, Any]] | None = None
