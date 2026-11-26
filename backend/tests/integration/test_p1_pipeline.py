import subprocess
import uuid

import pytest
from sqlalchemy import func, select

from app.db.models import DocStatus, Document, DocumentPage, FileKind, PageSource
from app.db.session import SyncSessionLocal
from app.services.extraction import ExtractedPage
from app.workers.tasks import _upsert_pages


@pytest.mark.integration
def test_alembic_downgrade_and_upgrade() -> None:
    res_down = subprocess.run(
        ["alembic", "downgrade", "base"], check=False, capture_output=True, text=True
    )
    assert res_down.returncode == 0, res_down.stderr
    res_up = subprocess.run(
        ["alembic", "upgrade", "head"], check=False, capture_output=True, text=True
    )
    assert res_up.returncode == 0, res_up.stderr


@pytest.mark.integration
def test_worker_upsert_idempotent_on_retry() -> None:
    doc_id = uuid.uuid4()
    with SyncSessionLocal() as db:
        db.add(
            Document(
                id=doc_id,
                original_name="retry.pdf",
                storage_key="retry_key",
                sha256="0" * 64,
                mime_type="application/pdf",
                kind=FileKind.PDF,
                size_bytes=123,
                status=DocStatus.PROCESSING,
            )
        )
        db.commit()

    page = ExtractedPage(
        page_number=1,
        source=PageSource.NATIVE,
        text="Hello retry",
        char_count=11,
        quality_score=1.0,
        duration_ms=5,
    )
    _upsert_pages(doc_id, [page])
    _upsert_pages(doc_id, [page])

    with SyncSessionLocal() as db:
        count = db.scalar(
            select(func.count()).select_from(DocumentPage).where(DocumentPage.document_id == doc_id)
        )
        assert count == 1
        doc = db.get(Document, doc_id)
        if doc is not None:
            db.delete(doc)
            db.commit()
