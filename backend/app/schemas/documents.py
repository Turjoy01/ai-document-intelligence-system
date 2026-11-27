from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel

from app.db.models import DocStatus, FileKind, PageSource, StageStatus


class DocumentUploadItem(BaseModel):
    document_id: UUID
    filename: str
    status: DocStatus
    duplicate_of: UUID | None = None


class RejectedFileItem(BaseModel):
    filename: str
    error_code: str
    message: str


class DocumentUploadResponse(BaseModel):
    items: list[DocumentUploadItem]
    rejected: list[RejectedFileItem]


class DocumentSummary(BaseModel):
    id: UUID
    original_name: str
    kind: FileKind
    mime_type: str
    size_bytes: int
    page_count: int | None
    status: DocStatus
    current_stage: str | None
    progress: Decimal
    error_code: str | None
    duplicate_of: UUID | None
    uploaded_at: datetime
    finished_at: datetime | None


class DocumentListResponse(BaseModel):
    items: list[DocumentSummary]
    next_cursor: str | None = None


class DocumentDetailResponse(DocumentSummary):
    sha256: str
    error_message: str | None
    attempts: int
    started_at: datetime | None
    total_ms: int | None
    ocr_ms: int | None
    ai_ms: int | None


class DocumentStatusResponse(BaseModel):
    status: DocStatus
    current_stage: str | None
    progress: Decimal
    error_code: str | None
    updated_at: datetime


class ProcessingEventItem(BaseModel):
    id: int
    stage: str
    chunk_idx: int | None
    status: StageStatus
    message: str | None
    duration_ms: int | None
    meta: dict[str, Any]
    created_at: datetime


class DocumentEventsResponse(BaseModel):
    items: list[ProcessingEventItem]


class DocumentPageItem(BaseModel):
    page_number: int
    sheet_name: str | None
    source: PageSource
    text: str | None = None
    char_count: int
    ocr_confidence: Decimal | None
    quality_score: Decimal | None
    warnings: list[Any]
    duration_ms: int | None


class DocumentPagesResponse(BaseModel):
    items: list[DocumentPageItem]
    next_cursor: str | None = None


class ReprocessRequest(BaseModel):
    from_stage: Literal["auto", "extract_text", "ai_extract", "validate", "index"] = "auto"
    force_ocr: bool = False


class ReprocessResponse(BaseModel):
    document_id: UUID
    status: DocStatus
    from_stage: str
    attempts: int
