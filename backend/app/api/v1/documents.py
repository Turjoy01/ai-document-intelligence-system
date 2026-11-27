import base64
import contextlib
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import and_, desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import DocIntError, NotFoundError, UnsupportedFileError
from app.core.security import require_api_key
from app.db.models import DocStatus, Document, DocumentPage, FileKind, ProcessingEvent, StageStatus
from app.db.session import get_db
from app.schemas.documents import (
    DocumentDetailResponse,
    DocumentEventsResponse,
    DocumentListResponse,
    DocumentPageItem,
    DocumentPagesResponse,
    DocumentStatusResponse,
    DocumentSummary,
    DocumentUploadItem,
    DocumentUploadResponse,
    ProcessingEventItem,
    RejectedFileItem,
    ReprocessRequest,
    ReprocessResponse,
)
from app.services.extraction import render_image_frame_png, render_pdf_page_png
from app.services.ingestion import (
    delete_blob,
    resolve_blob_path,
    sniff_file,
    stream_upload_to_storage,
)
from app.services.search.qdrant_store import QdrantStore
from app.workers.tasks import index_document, orchestrate_document

router = APIRouter(
    prefix="/api/v1/documents",
    tags=["documents"],
    dependencies=[Depends(require_api_key)],
)


def _encode_cursor(ts: datetime, doc_id: UUID) -> str:
    raw = f"{ts.isoformat()}|{doc_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    raw = base64.urlsafe_b64decode(cursor.encode()).decode()
    ts_str, id_str = raw.split("|", 1)
    return datetime.fromisoformat(ts_str), UUID(id_str)


@router.post("", response_model=DocumentUploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_documents(
    request: Request,
    files: list[UploadFile],
    dedupe: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DocumentUploadResponse:
    del request
    items: list[DocumentUploadItem] = []
    rejected: list[RejectedFileItem] = []
    max_bytes = settings.max_file_mb * 1024 * 1024
    enqueued_ids: list[UUID] = []

    for upload in files:
        filename = (upload.filename or "unnamed").strip() or "unnamed"
        blob = None
        try:
            blob = await stream_upload_to_storage(upload, settings.storage_dir, max_bytes)
            sniff = sniff_file(blob.path, filename)

            duplicate_of: UUID | None = None
            if dedupe:
                duplicate_of = await db.scalar(
                    select(Document.id)
                    .where(Document.sha256 == blob.sha256)
                    .order_by(Document.uploaded_at.asc())
                    .limit(1)
                )

            doc = Document(
                original_name=filename[:255],
                storage_key=blob.storage_key,
                sha256=blob.sha256,
                mime_type=sniff.mime_type,
                kind=sniff.kind,
                size_bytes=blob.size_bytes,
                status=DocStatus.QUEUED,
                current_stage="ingest",
                progress=5,
                duplicate_of=duplicate_of,
            )
            db.add(doc)
            await db.flush()
            db.add(
                ProcessingEvent(
                    document_id=doc.id,
                    stage="ingest",
                    status=StageStatus.SUCCEEDED,
                    message=f"Stored {blob.size_bytes} bytes ({sniff.kind.value})",
                )
            )
            await db.commit()
            enqueued_ids.append(doc.id)
            items.append(
                DocumentUploadItem(
                    document_id=doc.id,
                    filename=filename,
                    status=DocStatus.QUEUED,
                    duplicate_of=duplicate_of,
                )
            )
        except DocIntError as exc:
            await db.rollback()
            if blob is not None:
                delete_blob(settings.storage_dir, blob.storage_key)
            rejected.append(
                RejectedFileItem(filename=filename, error_code=exc.error_code, message=exc.detail)
            )
        finally:
            await upload.close()

    for doc_id in enqueued_ids:
        orchestrate_document.delay(str(doc_id))

    return DocumentUploadResponse(items=items, rejected=rejected)


@router.get("", response_model=DocumentListResponse)
async def list_documents(
    status_filter: DocStatus | None = Query(default=None, alias="status"),
    kind: FileKind | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> DocumentListResponse:
    stmt = select(Document)
    filters = []
    if status_filter is not None:
        filters.append(Document.status == status_filter)
    if kind is not None:
        filters.append(Document.kind == kind)
    if q:
        filters.append(Document.original_name.ilike(f"%{q}%"))
    if cursor:
        c_ts, c_id = _decode_cursor(cursor)
        filters.append(
            or_(
                Document.uploaded_at < c_ts,
                and_(Document.uploaded_at == c_ts, Document.id < c_id),
            )
        )
    if filters:
        stmt = stmt.where(*filters)

    stmt = stmt.order_by(desc(Document.uploaded_at), desc(Document.id)).limit(limit + 1)
    rows = list((await db.scalars(stmt)).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        _encode_cursor(page_rows[-1].uploaded_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )

    return DocumentListResponse(
        items=[
            DocumentSummary(
                id=d.id,
                original_name=d.original_name,
                kind=d.kind,
                mime_type=d.mime_type,
                size_bytes=d.size_bytes,
                page_count=d.page_count,
                status=d.status,
                current_stage=d.current_stage,
                progress=d.progress,
                error_code=d.error_code,
                duplicate_of=d.duplicate_of,
                uploaded_at=d.uploaded_at,
                finished_at=d.finished_at,
            )
            for d in page_rows
        ],
        next_cursor=next_cursor,
    )


@router.get("/{document_id}", response_model=DocumentDetailResponse)
async def get_document(
    document_id: UUID, db: AsyncSession = Depends(get_db)
) -> DocumentDetailResponse:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    return DocumentDetailResponse(
        id=doc.id,
        original_name=doc.original_name,
        kind=doc.kind,
        mime_type=doc.mime_type,
        size_bytes=doc.size_bytes,
        page_count=doc.page_count,
        status=doc.status,
        current_stage=doc.current_stage,
        progress=doc.progress,
        error_code=doc.error_code,
        duplicate_of=doc.duplicate_of,
        uploaded_at=doc.uploaded_at,
        finished_at=doc.finished_at,
        sha256=doc.sha256,
        error_message=doc.error_message,
        attempts=doc.attempts,
        started_at=doc.started_at,
        total_ms=doc.total_ms,
        ocr_ms=doc.ocr_ms,
        ai_ms=doc.ai_ms,
    )


@router.get("/{document_id}/status", response_model=DocumentStatusResponse)
async def get_document_status(
    document_id: UUID, db: AsyncSession = Depends(get_db)
) -> DocumentStatusResponse:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    return DocumentStatusResponse(
        status=doc.status,
        current_stage=doc.current_stage,
        progress=doc.progress,
        error_code=doc.error_code,
        updated_at=doc.finished_at or doc.started_at or doc.uploaded_at,
    )


@router.get("/{document_id}/events", response_model=DocumentEventsResponse)
async def get_document_events(
    document_id: UUID, db: AsyncSession = Depends(get_db)
) -> DocumentEventsResponse:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    rows = list(
        (
            await db.scalars(
                select(ProcessingEvent)
                .where(ProcessingEvent.document_id == document_id)
                .order_by(ProcessingEvent.created_at.asc(), ProcessingEvent.id.asc())
            )
        ).all()
    )
    return DocumentEventsResponse(
        items=[
            ProcessingEventItem(
                id=e.id,
                stage=e.stage,
                chunk_idx=e.chunk_idx,
                status=e.status,
                message=e.message,
                duration_ms=e.duration_ms,
                meta=e.meta,
                created_at=e.created_at,
            )
            for e in rows
        ]
    )


@router.get("/{document_id}/pages", response_model=DocumentPagesResponse)
async def get_document_pages(
    document_id: UUID,
    include_text: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: int | None = Query(default=None, ge=0),
    db: AsyncSession = Depends(get_db),
) -> DocumentPagesResponse:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")

    stmt = select(DocumentPage).where(DocumentPage.document_id == document_id)
    if cursor is not None:
        stmt = stmt.where(DocumentPage.page_number > cursor)
    stmt = stmt.order_by(DocumentPage.page_number.asc()).limit(limit + 1)

    rows = list((await db.scalars(stmt)).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = str(page_rows[-1].page_number) if has_more and page_rows else None

    return DocumentPagesResponse(
        items=[
            DocumentPageItem(
                page_number=p.page_number,
                sheet_name=p.sheet_name,
                source=p.source,
                text=p.text if include_text else None,
                char_count=p.char_count,
                ocr_confidence=p.ocr_confidence,
                quality_score=p.quality_score,
                warnings=p.warnings,
                duration_ms=p.duration_ms,
            )
            for p in page_rows
        ],
        next_cursor=next_cursor,
    )


@router.get("/{document_id}/pages/{page_number}/image")
async def get_page_image(
    document_id: UUID,
    page_number: int,
    w: int = Query(default=1000, ge=100, le=3000),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    if doc.kind not in (FileKind.PDF, FileKind.IMAGE):
        raise UnsupportedFileError("Page image rendering is only supported for PDF and image files")

    blob_path = resolve_blob_path(settings.storage_dir, doc.storage_key)
    try:
        if doc.kind == FileKind.PDF:
            png_bytes = render_pdf_page_png(blob_path, page_number, width=w)
        else:
            png_bytes = render_image_frame_png(
                blob_path, page_number, width=w, max_pixels=settings.max_pixels
            )
    except ValueError as exc:
        raise NotFoundError(str(exc)) from exc

    return Response(content=png_bytes, media_type="image/png")


@router.get("/{document_id}/file")
async def download_document_file(
    document_id: UUID,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    blob_path = resolve_blob_path(settings.storage_dir, doc.storage_key)
    if not blob_path.exists():
        raise NotFoundError("Document file not found in storage")
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(doc.original_name).name) or "document"
    return FileResponse(
        path=blob_path,
        media_type=doc.mime_type,
        filename=safe_name,
    )


@router.post(
    "/{document_id}/reprocess",
    response_model=ReprocessResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reprocess_document(
    document_id: UUID,
    payload: ReprocessRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> ReprocessResponse:
    req = payload or ReprocessRequest()
    doc = await db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")

    target_stage = req.from_stage
    if target_stage == "auto":
        succeeded = set(
            (
                await db.scalars(
                    select(ProcessingEvent.stage).where(
                        ProcessingEvent.document_id == document_id,
                        ProcessingEvent.status == StageStatus.SUCCEEDED,
                    )
                )
            ).all()
        )
        ordered_stages = ("extract_text", "ai_extract", "validate", "index")
        target_stage = next((s for s in ordered_stages if s not in succeeded), "extract_text")

    doc.status = DocStatus.QUEUED
    doc.current_stage = target_stage
    doc.error_code = None
    doc.error_message = None
    doc.attempts += 1
    db.add(
        ProcessingEvent(
            document_id=doc.id,
            stage=target_stage,
            status=StageStatus.RETRY,
            message=f"Reprocess requested from {target_stage}",
        )
    )
    await db.commit()

    if target_stage == "index":
        index_document.delay(str(doc.id))
    else:
        orchestrate_document.delay(str(doc.id), req.force_ocr)

    return ReprocessResponse(
        document_id=doc.id,
        status=doc.status,
        from_stage=target_stage,
        attempts=doc.attempts,
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: UUID,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> None:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    storage_key = doc.storage_key
    await db.delete(doc)
    await db.commit()
    delete_blob(settings.storage_dir, storage_key)
    with contextlib.suppress(Exception):
        QdrantStore(settings).delete_document(document_id)
