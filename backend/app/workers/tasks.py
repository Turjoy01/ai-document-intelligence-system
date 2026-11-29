import asyncio
import json
import logging
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import redis
from celery import chord, group
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.errors import DocIntError
from app.db.models import (
    DocStatus,
    Document,
    DocumentPage,
    FileKind,
    Invoice,
    InvoiceLineItem,
    IssueSeverity,
    PageSource,
    ProcessingEvent,
    ReconciliationResult,
    ReviewStatus,
    StageStatus,
    ValidationIssue,
)
from app.db.session import SyncSessionLocal
from app.services.ai import (
    ProcessedInvoice,
    extract_invoice_span,
    extract_invoices_from_spreadsheet,
    get_llm_provider,
)
from app.services.extraction import (
    ExtractedPage,
    TesseractEngine,
    count_image_frames,
    extract_image_frames,
    extract_pdf_chunk,
    parse_spreadsheet,
)
from app.services.extraction.segmenter import PageInput, segment_pages
from app.services.ingestion import inspect_pdf_limits, resolve_blob_path
from app.services.reconciliation import reconcile_invoice_sets
from app.services.search.chunking import build_invoice_summary_text, chunk_page_text
from app.services.search.embeddings import get_embedding_provider
from app.services.search.qdrant_store import QdrantPointInput, QdrantStore, build_point_id
from app.services.validation import revalidate_invoice_sync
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
            logger.warning("Document not found", extra={"document_id": document_id})
            return
        doc.status = DocStatus.PROCESSING
        doc.current_stage = "extract_text"
        doc.progress = Decimal(5)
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
                    doc.progress = Decimal(45)
                    db.commit()
            dur = int((time.perf_counter() - t0) * 1000)
            _record_event(
                doc_uuid, "extract_text", StageStatus.SUCCEEDED, chunk_idx=0, duration_ms=dur
            )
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
        logger.exception("Unexpected orchestration error", extra={"document_id": document_id})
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
            select(func.count())
            .select_from(DocumentPage)
            .where(DocumentPage.document_id == doc_uuid)
        ) or 0
        doc = db.get(Document, doc_uuid)
        if doc is not None and page_count > 0:
            pct = min(45.0, round(5.0 + 40.0 * (done_count / page_count), 2))
            doc.progress = Decimal(str(pct))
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
            select(func.count())
            .select_from(DocumentPage)
            .where(DocumentPage.document_id == doc_uuid)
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
        db.scalar(
            select(func.count())
            .select_from(DocumentPage)
            .where(
                DocumentPage.document_id == doc_uuid,
                func.jsonb_array_length(DocumentPage.warnings) > 0,
            )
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
        doc.progress = Decimal(45)
        doc.current_stage = "segment"
        db.add(
            ProcessingEvent(
                document_id=doc_uuid,
                stage="extract_text",
                status=StageStatus.SUCCEEDED,
                message=f"Extracted {total_pages} pages ({failed_pages} failed)",
                duration_ms=int((now - doc.started_at).total_seconds() * 1000)
                if doc.started_at
                else None,
            )
        )
        db.commit()

    segment_document.delay(document_id)


def _upsert_processed_invoice(doc_uuid: uuid.UUID, proc: ProcessedInvoice) -> uuid.UUID:
    settings = get_settings()
    has_err = any(i.severity == IssueSeverity.ERROR for i in proc.issues)
    req_missing = any(
        v is None
        for v in (proc.invoice_number, proc.invoice_date, proc.supplier_name, proc.total)
    )
    needs_rev = (
        has_err
        or req_missing
        or float(proc.overall_confidence) < settings.review_conf_threshold
        or proc.segmentation_uncertain
    )
    rev_status = ReviewStatus.NEEDS_REVIEW if needs_rev else ReviewStatus.AUTO_OK

    stmt = pg_insert(Invoice).values(
        document_id=doc_uuid,
        span_index=proc.span_index,
        page_start=proc.page_start,
        page_end=proc.page_end,
        sheet_name=proc.sheet_name,
        invoice_number=proc.invoice_number,
        invoice_number_norm=proc.invoice_number_norm,
        invoice_date=proc.invoice_date,
        due_date=proc.due_date,
        supplier_name=proc.supplier_name,
        supplier_norm=proc.supplier_norm,
        customer_name=proc.customer_name,
        currency=proc.currency,
        subtotal=proc.subtotal,
        tax=proc.tax,
        discount=proc.discount,
        other_charges=proc.other_charges,
        total=proc.total,
        extraction_method=proc.extraction_method,
        overall_confidence=proc.overall_confidence,
        review_status=rev_status,
        field_meta=proc.field_meta,
        raw_llm_output=proc.raw_llm_output,
        segmentation_uncertain=proc.segmentation_uncertain,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["document_id", "span_index"],
        set_={
            "page_start": stmt.excluded.page_start,
            "page_end": stmt.excluded.page_end,
            "sheet_name": stmt.excluded.sheet_name,
            "invoice_number": stmt.excluded.invoice_number,
            "invoice_number_norm": stmt.excluded.invoice_number_norm,
            "invoice_date": stmt.excluded.invoice_date,
            "due_date": stmt.excluded.due_date,
            "supplier_name": stmt.excluded.supplier_name,
            "supplier_norm": stmt.excluded.supplier_norm,
            "customer_name": stmt.excluded.customer_name,
            "currency": stmt.excluded.currency,
            "subtotal": stmt.excluded.subtotal,
            "tax": stmt.excluded.tax,
            "discount": stmt.excluded.discount,
            "other_charges": stmt.excluded.other_charges,
            "total": stmt.excluded.total,
            "extraction_method": stmt.excluded.extraction_method,
            "overall_confidence": stmt.excluded.overall_confidence,
            "review_status": stmt.excluded.review_status,
            "field_meta": stmt.excluded.field_meta,
            "raw_llm_output": stmt.excluded.raw_llm_output,
            "segmentation_uncertain": stmt.excluded.segmentation_uncertain,
        },
    ).returning(Invoice.id)

    with SyncSessionLocal() as db:
        inv_id = db.execute(stmt).scalar_one()
        db.execute(delete(InvoiceLineItem).where(InvoiceLineItem.invoice_id == inv_id))
        for li in proc.line_items:
            db.add(
                InvoiceLineItem(
                    invoice_id=inv_id,
                    line_no=li.line_no,
                    description=li.description,
                    quantity=li.quantity,
                    unit_price=li.unit_price,
                    amount=li.amount,
                    tax_rate=li.tax_rate,
                    meta={
                        "confidence": str(li.confidence) if li.confidence is not None else None,
                        "evidence": li.evidence,
                    },
                )
            )
        db.execute(
            delete(ValidationIssue).where(
                ValidationIssue.invoice_id == inv_id,
                ValidationIssue.rule_code == "EVIDENCE_NOT_FOUND",
            )
        )
        for iss in proc.issues:
            db.add(
                ValidationIssue(
                    document_id=doc_uuid,
                    invoice_id=inv_id,
                    rule_code=iss.rule_code,
                    severity=iss.severity,
                    field=iss.field,
                    message=iss.message,
                )
            )
        db.flush()
        inv_obj = db.scalar(
            select(Invoice)
            .where(Invoice.id == inv_id)
            .options(selectinload(Invoice.line_items))
        )
        if inv_obj is not None:
            revalidate_invoice_sync(db, inv_obj, get_settings())
        db.commit()
    return inv_id


@celery_app.task(name="app.workers.tasks.segment_document")
def segment_document(document_id: str) -> None:
    settings = get_settings()
    doc_uuid = uuid.UUID(document_id)
    t0 = time.perf_counter()

    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is None or doc.status == DocStatus.FAILED:
            return
        kind = doc.kind
        storage_key = doc.storage_key
        page_rows = db.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == doc_uuid)
            .order_by(DocumentPage.page_number)
        ).all()
        page_inputs = [PageInput(page_number=p.page_number, text=p.text or "") for p in page_rows]

    if kind in (FileKind.XLSX, FileKind.XLS, FileKind.CSV):
        dur = int((time.perf_counter() - t0) * 1000)
        _record_event(doc_uuid, "segment", StageStatus.SKIPPED, duration_ms=dur)
        ai_extract_spreadsheet.apply_async(args=[document_id, storage_key, kind.value], queue="ai")
        return

    provider = get_llm_provider(settings)
    spans = asyncio.run(segment_pages(page_inputs, llm_provider=provider))
    if not spans:
        _fail_document(doc_uuid, "NO_TEXT_FOUND", "No pages available for segmentation", "segment")
        return

    dur = int((time.perf_counter() - t0) * 1000)
    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is not None:
            doc.current_stage = "ai_extract"
            doc.progress = Decimal(50)
            db.add(
                ProcessingEvent(
                    document_id=doc_uuid,
                    stage="segment",
                    status=StageStatus.SUCCEEDED,
                    message=f"Segmented into {len(spans)} invoice span(s)",
                    duration_ms=dur,
                )
            )
            db.commit()

    span_tasks = [
        ai_extract_span_task.s(
            document_id, s.span_index, s.page_start, s.page_end, s.uncertain, len(spans)
        ).set(queue="ai")
        for s in spans
    ]
    chord(group(span_tasks))(finalize_ai_extraction.s(document_id).set(queue="default"))


@celery_app.task(
    name="app.workers.tasks.ai_extract_spreadsheet",
    queue="ai",
    bind=True,
    max_retries=2,
    default_retry_delay=5,
)
def ai_extract_spreadsheet(
    self: object, document_id: str, storage_key: str, kind_value: str
) -> None:
    settings = get_settings()
    doc_uuid = uuid.UUID(document_id)
    t0 = time.perf_counter()
    blob_path = resolve_blob_path(settings.storage_dir, storage_key)
    pages = parse_spreadsheet(
        blob_path,
        FileKind(kind_value),
        max_sheets=settings.max_sheets,
        max_rows=settings.max_sheet_rows,
    )
    provider = get_llm_provider(settings)
    processed = asyncio.run(extract_invoices_from_spreadsheet(pages, llm_provider=provider))
    for proc in processed:
        _upsert_processed_invoice(doc_uuid, proc)

    dur = int((time.perf_counter() - t0) * 1000)
    _record_event(
        doc_uuid,
        "ai_extract",
        StageStatus.SUCCEEDED,
        message=f"Extracted {len(processed)} invoice(s) from spreadsheet",
        duration_ms=dur,
    )
    finalize_ai_extraction([dur], document_id)


@celery_app.task(
    name="app.workers.tasks.ai_extract_span_task",
    queue="ai",
    bind=True,
    max_retries=3,
    default_retry_delay=5,
)
def ai_extract_span_task(
    self: object,
    document_id: str,
    span_index: int,
    page_start: int,
    page_end: int,
    segmentation_uncertain: bool,
    total_spans: int,
) -> int:
    settings = get_settings()
    doc_uuid = uuid.UUID(document_id)
    t0 = time.perf_counter()

    with SyncSessionLocal() as db:
        rows = db.scalars(
            select(DocumentPage)
            .where(
                DocumentPage.document_id == doc_uuid,
                DocumentPage.page_number >= page_start,
                DocumentPage.page_number <= page_end,
            )
            .order_by(DocumentPage.page_number)
        ).all()
        pages = [
            ExtractedPage(
                page_number=r.page_number,
                source=r.source,
                text=r.text or "",
                char_count=r.char_count,
                quality_score=float(r.quality_score or 1.0),
                duration_ms=r.duration_ms or 0,
                sheet_name=r.sheet_name,
                ocr_confidence=float(r.ocr_confidence) if r.ocr_confidence is not None else None,
                warnings=list(r.warnings or []),
            )
            for r in rows
        ]

    provider = get_llm_provider(settings)
    try:
        proc = asyncio.run(
            extract_invoice_span(
                pages,
                span_index=span_index,
                llm_provider=provider,
                settings=settings,
                segmentation_uncertain=segmentation_uncertain,
            )
        )
        _upsert_processed_invoice(doc_uuid, proc)
    except DocIntError as exc:
        retries = getattr(getattr(self, "request", None), "retries", 0)
        max_r = getattr(self, "max_retries", 3)
        if retries < max_r and exc.error_code in ("LLM_RATE_LIMITED", "LLM_UNAVAILABLE"):
            retry_fn = getattr(self, "retry", None)
            if callable(retry_fn):
                raise retry_fn(exc=exc, countdown=2**retries) from exc
        _record_event(
            doc_uuid,
            "ai_extract",
            StageStatus.FAILED,
            chunk_idx=span_index,
            message=f"{exc.error_code}: {exc.detail[:200]}",
        )
        fallback = ProcessedInvoice(
            span_index=span_index,
            page_start=page_start,
            page_end=page_end,
            sheet_name=None,
            invoice_number=None,
            invoice_number_norm=None,
            invoice_date=None,
            due_date=None,
            supplier_name=None,
            supplier_norm=None,
            customer_name=None,
            currency=None,
            subtotal=None,
            tax=None,
            discount=None,
            other_charges=None,
            total=None,
            extraction_method=provider.provider_name,
            overall_confidence=Decimal(0),
            field_meta={},
            raw_llm_output={"error": exc.error_code, "detail": exc.detail},
            segmentation_uncertain=True,
        )
        _upsert_processed_invoice(doc_uuid, fallback)
        return int((time.perf_counter() - t0) * 1000)

    dur = int((time.perf_counter() - t0) * 1000)
    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is not None and total_spans > 0:
            done_inv = db.scalar(
                select(func.count()).select_from(Invoice).where(Invoice.document_id == doc_uuid)
            ) or 0
            doc.progress = Decimal(str(min(80.0, round(50 + 30 * (done_inv / total_spans), 2))))
        db.add(
            ProcessingEvent(
                document_id=doc_uuid,
                stage="ai_extract",
                chunk_idx=span_index,
                status=StageStatus.SUCCEEDED,
                duration_ms=dur,
                meta={"page_start": page_start, "page_end": page_end},
            )
        )
        db.commit()
    return dur


@celery_app.task(name="app.workers.tasks.finalize_ai_extraction")
def finalize_ai_extraction(span_durations: list[int] | None, document_id: str) -> None:
    doc_uuid = uuid.UUID(document_id)
    now = datetime.now(UTC)

    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is None or doc.status == DocStatus.FAILED:
            return

        needs_rev_count = db.scalar(
            select(func.count())
            .select_from(Invoice)
            .where(
                Invoice.document_id == doc_uuid,
                Invoice.review_status == ReviewStatus.NEEDS_REVIEW,
            )
        ) or 0
        warn_count = db.scalar(
            select(func.count())
            .select_from(ValidationIssue)
            .where(ValidationIssue.document_id == doc_uuid)
        ) or 0

        doc.ai_ms = sum(span_durations) if span_durations else 0
        doc.progress = Decimal(100)
        doc.current_stage = "completed"
        if needs_rev_count > 0:
            doc.status = DocStatus.NEEDS_REVIEW
        elif warn_count > 0:
            doc.status = DocStatus.COMPLETED_WITH_ISSUES
        else:
            doc.status = DocStatus.COMPLETED
        doc.finished_at = now
        if doc.started_at is not None:
            doc.total_ms = int((now - doc.started_at).total_seconds() * 1000)
        db.commit()

    index_document.delay(document_id)


@celery_app.task(
    name="app.workers.tasks.index_document",
    bind=True,
    max_retries=3,
    default_retry_delay=15,
)
def index_document(self: object, document_id: str) -> dict[str, int]:
    """Chunk pages and invoice summaries, embed with e5 passage prefix, and upsert to Qdrant."""
    settings = get_settings()
    doc_uuid = uuid.UUID(document_id)
    t0 = time.perf_counter()

    with SyncSessionLocal() as db:
        doc = db.get(Document, doc_uuid)
        if doc is None:
            return {"points": 0}
        pages = list(
            db.scalars(
                select(DocumentPage)
                .where(DocumentPage.document_id == doc_uuid)
                .order_by(DocumentPage.page_number.asc())
            ).all()
        )
        invoices = list(
            db.scalars(select(Invoice).where(Invoice.document_id == doc_uuid)).all()
        )
        doc.current_stage = "index"
        db.commit()

    texts: list[str] = []
    meta_rows: list[tuple[str, dict[str, object]]] = []

    for page in pages:
        if not page.text:
            continue
        for chunk in chunk_page_text(page.text):
            pid = build_point_id(doc_uuid, "page", f"{page.page_number}:{chunk.chunk_index}")
            texts.append(chunk.text)
            meta_rows.append(
                (
                    pid,
                    {
                        "document_id": str(doc_uuid),
                        "invoice_id": None,
                        "chunk_type": "page",
                        "page_number": page.page_number,
                        "text_preview": chunk.text[:300],
                    },
                )
            )

    for inv in invoices:
        summary_text = build_invoice_summary_text(
            {
                "invoice_number": inv.invoice_number,
                "supplier_name": inv.supplier_name,
                "customer_name": inv.customer_name,
                "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
                "currency": inv.currency,
                "total": str(inv.total) if inv.total is not None else None,
            }
        )
        pid = build_point_id(doc_uuid, "invoice_summary", str(inv.id))
        texts.append(summary_text)
        meta_rows.append(
            (
                pid,
                {
                    "document_id": str(doc_uuid),
                    "invoice_id": str(inv.id),
                    "chunk_type": "invoice_summary",
                    "page_number": inv.page_start,
                    "supplier_norm": inv.supplier_norm,
                    "invoice_number_norm": inv.invoice_number_norm,
                    "currency": inv.currency,
                    "invoice_date": (
                        f"{inv.invoice_date.isoformat()}T00:00:00Z" if inv.invoice_date else None
                    ),
                    "total": float(inv.total) if inv.total is not None else None,
                    "text_preview": summary_text[:300],
                },
            )
        )

    if not texts:
        _record_event(doc_uuid, "index", StageStatus.SKIPPED, message="No text to index")
        return {"points": 0}

    try:
        vectors = get_embedding_provider(settings).embed_passages(texts)
        points = [
            QdrantPointInput(point_id=pid, vector=vec, payload=payload)
            for (pid, payload), vec in zip(meta_rows, vectors, strict=True)
        ]
        QdrantStore(settings).upsert_points(points)
        dur = int((time.perf_counter() - t0) * 1000)
        _record_event(
            doc_uuid,
            "index",
            StageStatus.SUCCEEDED,
            message=f"Indexed {len(points)} chunks",
            duration_ms=dur,
        )
        return {"points": len(points)}
    except Exception as exc:
        logger.warning(
            "Qdrant indexing failed (non-fatal, marked index_pending)",
            extra={"document_id": document_id, "error": str(exc)},
        )
        _record_event(
            doc_uuid,
            "index",
            StageStatus.RETRY,
            message=f"index_pending: {str(exc)[:200]}",
        )
        retry_fn = getattr(self, "retry", None)
        if callable(retry_fn):
            raise retry_fn(exc=exc) from exc
        return {"points": 0}


@celery_app.task(name="app.workers.tasks.run_reconciliation_task")
def run_reconciliation_task(
    run_id: str,
    left_document_ids: list[str],
    right_document_ids: list[str],
    comparison_type: str,
    tolerance: str,
) -> dict[str, int]:
    """Compare left and right document invoices and persist ReconciliationResult rows."""
    settings = get_settings()
    tol = Decimal(tolerance)
    left_uuids = [uuid.UUID(x) for x in left_document_ids]
    right_uuids = [uuid.UUID(x) for x in right_document_ids]

    with SyncSessionLocal() as db:
        left_invs = list(
            db.scalars(
                select(Invoice)
                .where(Invoice.document_id.in_(left_uuids))
                .options(selectinload(Invoice.line_items))
            ).all()
        )
        right_invs = list(
            db.scalars(
                select(Invoice)
                .where(Invoice.document_id.in_(right_uuids))
                .options(selectinload(Invoice.line_items))
            ).all()
        )
        rows = reconcile_invoice_sets(
            left_invs,
            right_invs,
            comparison_type=comparison_type,
            tolerance=tol,
        )
        inv_doc_map = {inv.id: inv.document_id for inv in [*left_invs, *right_invs]}
        issue_code = (
            "SPREADSHEET_MISMATCH" if comparison_type == "pdf_to_excel" else "CROSS_DOC_MISMATCH"
        )
        result_ids: list[str] = []
        flagged_invs: set[uuid.UUID] = set()

        for row in rows:
            rec = ReconciliationResult(
                comparison_type=row.comparison_type,
                match_key=row.match_key,
                left_invoice_id=row.left_invoice_id,
                right_invoice_id=row.right_invoice_id,
                field=row.field,
                left_value=row.left_value,
                right_value=row.right_value,
                difference=row.difference,
                status=row.status,
                requires_review=row.requires_review,
            )
            db.add(rec)
            db.flush()
            result_ids.append(str(rec.id))

            if row.status == "mismatch":
                for inv_id in (row.left_invoice_id, row.right_invoice_id):
                    if inv_id is not None and inv_id in inv_doc_map:
                        flagged_invs.add(inv_id)
                        db.add(
                            ValidationIssue(
                                document_id=inv_doc_map[inv_id],
                                invoice_id=inv_id,
                                rule_code=issue_code,
                                severity=IssueSeverity.ERROR,
                                field=row.field,
                                message=(
                                    f"Reconciliation mismatch on {row.match_key} "
                                    f"({row.field}): {row.left_value} vs {row.right_value}"
                                ),
                                expected=row.left_value,
                                actual=row.right_value,
                            )
                        )

        if flagged_invs:
            for inv in db.scalars(select(Invoice).where(Invoice.id.in_(flagged_invs))).all():
                inv.review_status = ReviewStatus.NEEDS_REVIEW
        db.commit()

    rclient = redis.from_url(settings.redis_url)
    try:
        rclient.setex(
            f"recon:run:{run_id}",
            7 * 86400,
            json.dumps(
                {
                    "run_id": run_id,
                    "status": "completed",
                    "comparison_type": comparison_type,
                    "tolerance": tolerance,
                    "result_ids": result_ids,
                }
            ),
        )
    finally:
        rclient.close()
    return {"results": len(result_ids)}
