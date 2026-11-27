from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.models import (
    Correction,
    DocStatus,
    Document,
    FileKind,
    Invoice,
    InvoiceLineItem,
    IssueSeverity,
    ReviewStatus,
    ValidationIssue,
)
from app.db.session import get_db
from app.main import app


def _headers() -> dict[str, str]:
    return {"X-API-Key": get_settings().api_key}


def _make_invoice(
    *,
    inv_id: uuid.UUID | None = None,
    doc_id: uuid.UUID | None = None,
    review_status: ReviewStatus = ReviewStatus.NEEDS_REVIEW,
    issues: list[ValidationIssue] | None = None,
) -> Invoice:
    now = datetime.now(UTC)
    iid = inv_id or uuid.uuid4()
    did = doc_id or uuid.uuid4()
    inv = Invoice(
        id=iid,
        document_id=did,
        span_index=0,
        page_start=1,
        page_end=1,
        invoice_number="INV-001",
        invoice_number_norm="INV1",
        invoice_date=date(2025, 3, 1),
        supplier_name="Acme Corp",
        supplier_norm="acme",
        customer_name="Beta LLC",
        currency="USD",
        subtotal=Decimal("100.0000"),
        tax=Decimal("10.0000"),
        discount=Decimal("0.0000"),
        other_charges=Decimal("0.0000"),
        total=Decimal("120.0000"),
        extraction_method="llm",
        overall_confidence=Decimal("0.850"),
        review_status=review_status,
        field_meta={"total": {"method": "llm", "confidence": 0.85, "grounded": True}},
        segmentation_uncertain=False,
        created_at=now,
        updated_at=now,
    )
    inv.line_items = [
        InvoiceLineItem(
            id=uuid.uuid4(),
            invoice_id=iid,
            line_no=1,
            description="Service",
            quantity=Decimal("1.0000"),
            unit_price=Decimal("100.0000"),
            amount=Decimal("100.0000"),
            meta={},
        )
    ]
    inv.issues = issues or []
    inv.corrections = []
    return inv


def test_auth_required_on_p4_routes() -> None:
    client = TestClient(app)
    for path in ("/api/v1/invoices", "/api/v1/search", "/api/v1/review/queue", "/api/v1/stats"):
        resp = client.get(path)
        assert resp.status_code == 401
        assert resp.json()["error_code"] == "UNAUTHORIZED"


def test_patch_invoice_creates_audit_and_manual_meta() -> None:
    inv = _make_invoice()
    added: list[object] = []

    db = AsyncMock()
    db.scalar = AsyncMock(return_value=inv)
    db.add = MagicMock(side_effect=added.append)
    db.flush = AsyncMock()
    db.commit = AsyncMock()

    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        resp = client.patch(
            f"/api/v1/invoices/{inv.id}",
            headers=_headers(),
            json={
                "corrections": [
                    {"field": "total", "value": "110.00", "reason": "OCR misread"},
                ],
                "corrected_by": "alice",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    body = resp.json()
    assert Decimal(body["total"]) == Decimal("110.00")
    assert body["field_meta"]["total"]["method"] == "manual"
    assert body["review_status"] == "auto_ok"
    assert any(isinstance(x, Correction) and x.field == "total" for x in added)


def test_review_approve_blocked_on_unresolved_error_and_override_works() -> None:
    doc_id = uuid.uuid4()
    inv_id = uuid.uuid4()
    err_issue = ValidationIssue(
        id=uuid.uuid4(),
        document_id=doc_id,
        invoice_id=inv_id,
        rule_code="TOTAL_MISMATCH",
        severity=IssueSeverity.ERROR,
        field="total",
        message="Total mismatch",
        expected="110.00",
        actual="120.00",
        resolved=False,
        created_at=datetime.now(UTC),
    )
    inv = _make_invoice(inv_id=inv_id, doc_id=doc_id, issues=[err_issue])

    db = AsyncMock()
    db.scalar = AsyncMock(return_value=inv)
    db.add = MagicMock()
    db.commit = AsyncMock()

    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        blocked = client.post(
            f"/api/v1/invoices/{inv_id}/review",
            headers=_headers(),
            json={"decision": "approve", "note": ""},
        )
        assert blocked.status_code == 409
        assert blocked.json()["error_code"] == "CONFLICT"

        ok = client.post(
            f"/api/v1/invoices/{inv_id}/review",
            headers=_headers(),
            json={"decision": "approve", "override": True, "note": "Verified with vendor"},
        )
        assert ok.status_code == 200
        assert ok.json()["review_status"] == "reviewed"
        assert err_issue.resolved is True
    finally:
        app.dependency_overrides.clear()


def test_review_queue_orders_by_severity_then_confidence() -> None:
    inv_low_conf_no_err = _make_invoice(review_status=ReviewStatus.NEEDS_REVIEW)
    inv_low_conf_no_err.overall_confidence = Decimal("0.500")

    inv_err = _make_invoice(review_status=ReviewStatus.NEEDS_REVIEW)
    inv_err.overall_confidence = Decimal("0.950")
    inv_err.issues = [
        ValidationIssue(
            id=uuid.uuid4(),
            document_id=inv_err.document_id,
            invoice_id=inv_err.id,
            rule_code="TOTAL_MISMATCH",
            severity=IssueSeverity.ERROR,
            field="total",
            message="Mismatch",
            resolved=False,
            created_at=datetime.now(UTC),
        )
    ]

    scalars_res = MagicMock()
    scalars_res.all.return_value = [inv_low_conf_no_err, inv_err]
    db = AsyncMock()
    db.scalars = AsyncMock(return_value=scalars_res)

    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        resp = client.get("/api/v1/review/queue", headers=_headers())
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    assert items[0]["invoice"]["id"] == str(inv_err.id)
    assert items[0]["max_severity"] == "error"


def test_reprocess_auto_picks_first_non_succeeded_stage() -> None:
    doc = Document(
        id=uuid.uuid4(),
        original_name="test.pdf",
        storage_key="ab/cd/test.pdf",
        sha256="a" * 64,
        mime_type="application/pdf",
        kind=FileKind.PDF,
        size_bytes=100,
        status=DocStatus.FAILED,
        attempts=1,
    )
    scalars_res = MagicMock()
    scalars_res.all.return_value = ["extract_text"]
    db = AsyncMock()
    db.get = AsyncMock(return_value=doc)
    db.scalars = AsyncMock(return_value=scalars_res)
    db.add = MagicMock()
    db.commit = AsyncMock()

    app.dependency_overrides[get_db] = lambda: db
    try:
        with patch("app.api.v1.documents.orchestrate_document.delay") as mock_delay:
            client = TestClient(app)
            resp = client.post(
                f"/api/v1/documents/{doc.id}/reprocess",
                headers=_headers(),
                json={"from_stage": "auto", "force_ocr": False},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 202
    body = resp.json()
    assert body["from_stage"] == "ai_extract"
    assert body["attempts"] == 2
    mock_delay.assert_called_once()


def test_download_document_file_sanitizes_filename(tmp_path: Path) -> None:
    blob_rel = "aa/bb/file.pdf"
    blob_full = tmp_path / blob_rel
    blob_full.parent.mkdir(parents=True, exist_ok=True)
    blob_full.write_bytes(b"%PDF-1.4\n")

    doc = Document(
        id=uuid.uuid4(),
        original_name='../../bad"name;.pdf',
        storage_key=blob_rel,
        sha256="b" * 64,
        mime_type="application/pdf",
        kind=FileKind.PDF,
        size_bytes=9,
        status=DocStatus.COMPLETED,
    )
    db = AsyncMock()
    db.get = AsyncMock(return_value=doc)
    test_settings = Settings(storage_dir=str(tmp_path))

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: test_settings
    try:
        client = TestClient(app)
        resp = client.get(f"/api/v1/documents/{doc.id}/file", headers=_headers())
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    assert resp.content == b"%PDF-1.4\n"
    disp = resp.headers.get("content-disposition", "")
    assert ".." not in disp
    assert ";" not in disp.split("filename=")[-1]
