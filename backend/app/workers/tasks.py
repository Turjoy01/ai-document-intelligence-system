import logging
import time
import uuid
from datetime import UTC, datetime

from celery import chord, group
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import get_settings
from app.core.errors import DocIntError
from app.db.models import (
    DocStatus,
    Document,
    DocumentPage,
    FileKind,
    PageSource,
    ProcessingEvent,
    StageStatus,
)
from app.db.session import SyncSessionLocal
from app.services.extraction import (
    ExtractedPage,
    TesseractEngine,
    count_image_frames,
    extract_image_frames,
    extract_pdf_chunk,
    parse_spreadsheet,
)
from app.services.ingestion import inspect_pdf_limits, resolve_blob_path
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _upsert_pages(doc_uuid: uuid.UUID, pages: list[ExtractedPage]) -> None:
    if not pages:
        return
    values = [
        {
            "document_id": doc_uuid,
            "page_number": p.page_number,
            "sheet_name": p.sheet_name,
            "source": p.source,
            "text": p.text,
            "char_count": p.char_count,
            "ocr_confidence": p.ocr_confidence,
            "quality_score": p.quality_score,
            "warnings": p.warnings,
            "duration_ms": p.duration_ms,
        }
        for p in pages
    ]
    stmt = pg_insert(DocumentPage).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["document_id", "page_number"],
        set_={
            "sheet_name": stmt.excluded.sheet_name,
            "source": stmt.excluded.source,
            "text": stmt.excluded.text,
            "char_count": stmt.excluded.char_count,
            "ocr_confidence": stmt.excluded.ocr_confidence,
            "quality_score": stmt.excluded.quality_score,
            "warnings": stmt.excluded.warnings,
            "duration_ms": stmt.excluded.duration_ms,
        },
    )
    with SyncSessionLocal() as db:
        db.execute(stmt)
        db.commit()


def _record_event(
    doc_uuid: uuid.UUID,
    stage: str,
    status: StageStatus,
    *,
    chunk_idx: int | None = None,
    message: str | None = None,
    duration_ms: int | None = None,
) -> None:
    with SyncSessionLocal() as db:
        db.add(
            ProcessingEvent(
                document_id=doc_uuid,
                stage=stage,
                chunk_idx=chunk_idx,
                status=status,
                message=message,
                duration_ms=duration_ms,
            )
        )
        db.commit()


def _fail_document(doc_uuid: uuid.UUID, error_code: str, message: str, stage: str) -> None:
    now = datetime.now(UTC)
    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is not None:
            doc.status = DocStatus.FAILED
            doc.current_stage = stage
            doc.error_code = error_code
            doc.error_message = message[:500]
            doc.finished_at = now
            if doc.started_at is not None:
                doc.total_ms = int((now - doc.started_at).total_seconds() * 1000)
            db.add(
                ProcessingEvent(
                    document_id=doc_uuid,
                    stage=stage,
                    status=StageStatus.FAILED,
                    message=f"{error_code}: {message[:200]}",
                )
            )
            db.commit()


@celery_app.task(name="app.workers.tasks.ping")
def ping() -> str:
    logger.info("Worker ping executed")
    return "pong"


@celery_app.task(name="app.workers.tasks.orchestrate_document")
def orchestrate_document(document_id: str, force_ocr: bool = False) -> None:
    settings = get_settings()
    doc_uuid = uuid.UUID(document_id)
    now = datetime.now(UTC)

    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is None:
            logger.warning("Document not found for orchestration", extra={"document_id": document_id})
            return
        doc.status = DocStatus.PROCESSING
        doc.current_stage = "extract_text"
        doc.progress = 5
        doc.attempts += 1
        doc.started_at = doc.started_at or now
        doc.error_code = None
        doc.error_message = None
        storage_key = doc.storage_key
        kind = doc.kind
        db.commit()

    _record_event(doc_uuid, "extract_text", StageStatus.STARTED)
    blob_path = resolve_blob_path(settings.storage_dir, storage_key)

    try:
        if kind == FileKind.PDF:
            total_pages = inspect_pdf_limits(blob_path, settings.max_pages)
        elif kind == FileKind.IMAGE:
            total_pages = count_image_frames(blob_path, max_pixels=settings.max_pixels)
        else:
            t0 = time.perf_counter()
            pages = parse_spreadsheet(
                blob_path,
                kind,
                max_sheets=settings.max_sheets,
                max_rows=settings.max_sheet_rows,
            )
            _upsert_pages(doc_uuid, pages)
            with SyncSessionLocal() as db:
                doc = db.get(Document, doc_uuid)
                if doc is not None:
                    doc.page_count = len(pages)
                    doc.progress = 45
                    db.commit()
            dur = int((time.perf_counter() - t0) * 1000)
            _record_event(doc_uuid, "extract_text", StageStatus.SUCCEEDED, chunk_idx=0, duration_ms=dur)
            finalize_extraction.delay(None, document_id)
            return

        with SyncSessionLocal() as db:
            doc = db.get(Document, doc_uuid)
            if doc is not None:
                doc.page_count = total_pages
                db.commit()

        chunk_size = max(1, settings.pdf_chunk_size)
        chunks = [
            extract_text_chunk.s(
                document_id,
                start,
                min(start + chunk_size - 1, total_pages),
                idx,
                force_ocr,
            )
            for idx, start in enumerate(range(1, total_pages + 1, chunk_size))
        ]
        chord(group(chunks))(finalize_extraction.s(document_id))
    except DocIntError as exc:
        logger.warning(
            "Document failed during orchestration",
            extra={"document_id": document_id, "error_code": exc.error_code},
        )
        _fail_document(doc_uuid, exc.error_code, exc.detail, "extract_text")
    except Exception as exc:
        logger.exception("Unexpected error during orchestration", extra={"document_id": document_id})
        _fail_document(doc_uuid, "CORRUPTED_FILE", str(exc), "extract_text")


@celery_app.task(
    name="app.workers.tasks.extract_text_chunk",
    bind=True,
    max_retries=2,
    default_retry_delay=5,
)
def extract_text_chunk(
    self: object,
    document_id: str,
    start_page: int,
    end_page: int,
    chunk_idx: int,
    force_ocr: bool = False,
) -> dict[str, int]:
    settings = get_settings()
    doc_uuid = uuid.UUID(document_id)
    t0 = time.perf_counter()

    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is None:
            return {"pages": 0, "failed": 0}
        storage_key = doc.storage_key
        kind = doc.kind
        page_count = doc.page_count or end_page

    blob_path = resolve_blob_path(settings.storage_dir, storage_key)
    ocr_engine = TesseractEngine()

    if kind == FileKind.PDF:
        pages = extract_pdf_chunk(
            blob_path,
            start_page,
            end_page,
            ocr_engine=ocr_engine,
            settings=settings,
            force_ocr=force_ocr,
        )
    else:
        pages = extract_image_frames(
            blob_path,
            start_page,
            end_page,
            ocr_engine=ocr_engine,
            settings=settings,
        )

    _upsert_pages(doc_uuid, pages)
    dur = int((time.perf_counter() - t0) * 1000)

    with SyncSessionLocal() as db:
        done_count = db.scalar(
            select(func.count()).select_from(DocumentPage).where(DocumentPage.document_id == doc_uuid)
        ) or 0
        doc = db.get(Document, doc_uuid)
        if doc is not None and page_count > 0:
            doc.progress = min(45, round(5 + 40 * (done_count / page_count), 2))
        db.add(
            ProcessingEvent(
                document_id=doc_uuid,
                stage="extract_text",
                chunk_idx=chunk_idx,
                status=StageStatus.SUCCEEDED,
                duration_ms=dur,
                meta={"start_page": start_page, "end_page": end_page},
            )
        )
        db.commit()

    failed_count = sum(1 for p in pages if p.source == PageSource.FAILED)
    return {"pages": len(pages), "failed": failed_count}


@celery_app.task(name="app.workers.tasks.finalize_extraction")
def finalize_extraction(_chunk_results: object, document_id: str) -> None:
    settings = get_settings()
    doc_uuid = uuid.UUID(document_id)
    now = datetime.now(UTC)

    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is None or doc.status == DocStatus.FAILED:
            return

        total_pages = db.scalar(
            select(func.count()).select_from(DocumentPage).where(DocumentPage.document_id == doc_uuid)
        ) or 0
        failed_pages = db.scalar(
            select(func.count())
            .select_from(DocumentPage)
            .where(DocumentPage.document_id == doc_uuid, DocumentPage.source == PageSource.FAILED)
        ) or 0
        ocr_duration = db.scalar(
            select(func.coalesce(func.sum(DocumentPage.duration_ms), 0)).where(
                DocumentPage.document_id == doc_uuid,
                DocumentPage.source == PageSource.OCR,
            )
        ) or 0
        has_warnings = db.scalar(
            select(func.count())
            .select_from(DocumentPage)
            .where(DocumentPage.document_id == doc_uuid, func.jsonb_array_length(DocumentPage.warnings) > 0)
        ) or 0

        if total_pages == 0 or (failed_pages / total_pages) > settings.max_failed_page_ratio:
            doc.status = DocStatus.FAILED
            doc.error_code = "NO_TEXT_FOUND" if total_pages == 0 else "OCR_FAILED"
            doc.error_message = f"{failed_pages}/{total_pages} pages failed extraction"
            doc.finished_at = now
            if doc.started_at is not None:
                doc.total_ms = int((now - doc.started_at).total_seconds() * 1000)
            db.add(
                ProcessingEvent(
                    document_id=doc_uuid,
                    stage="extract_text",
                    status=StageStatus.FAILED,
                    message=doc.error_message,
                )
            )
            db.commit()
            return

        doc.ocr_ms = int(ocr_duration)
        doc.progress = 100
        doc.status = (
            DocStatus.COMPLETED_WITH_ISSUES
            if (failed_pages > 0 or has_warnings > 0)
            else DocStatus.COMPLETED
        )
        doc.finished_at = now
        if doc.started_at is not None:
            doc.total_ms = int((now - doc.started_at).total_seconds() * 1000)
        db.add(
            ProcessingEvent(
                document_id=doc_uuid,
                stage="extract_text",
                status=StageStatus.SUCCEEDED,
                message=f"Extracted {total_pages} pages ({failed_pages} failed)",
                duration_ms=doc.total_ms,
            )
        )
        db.commit()
