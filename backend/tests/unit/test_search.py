import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import MagicMock

from app.core.config import Settings
from app.db.models import Invoice, ReviewStatus
from app.services.search.chunking import build_invoice_summary_text, chunk_page_text
from app.services.search.embeddings import MockEmbeddingProvider
from app.services.search.engine import SearchHit, rrf_fuse
from app.services.search.qdrant_store import QdrantPointInput, QdrantStore, build_point_id


def _fake_invoice(inv_id: uuid.UUID, doc_id: uuid.UUID, supplier: str = "Acme") -> Invoice:
    now = datetime.now(UTC)
    return Invoice(
        id=inv_id,
        document_id=doc_id,
        span_index=0,
        page_start=1,
        page_end=1,
        invoice_number="INV-100",
        invoice_number_norm="INV100",
        invoice_date=date(2025, 3, 15),
        supplier_name=supplier,
        supplier_norm=supplier.lower(),
        currency="USD",
        total=Decimal("100.00"),
        extraction_method="llm",
        overall_confidence=Decimal("0.950"),
        review_status=ReviewStatus.AUTO_OK,
        field_meta={},
        segmentation_uncertain=False,
        created_at=now,
        updated_at=now,
    )


def test_chunk_page_text_respects_max_chars_and_overlap() -> None:
    text = " ".join(f"word{i}" for i in range(400))
    chunks = chunk_page_text(text, max_chars=200, overlap=40)
    assert len(chunks) > 1
    assert all(len(c.text) <= 200 for c in chunks)
    assert chunks[0].chunk_index == 0
    assert chunks[-1].chunk_index == len(chunks) - 1


def test_build_invoice_summary_text() -> None:
    summary = build_invoice_summary_text(
        {
            "invoice_number": "INV-42",
            "supplier_name": "Acme Power",
            "currency": "USD",
            "total": "250.00",
            "line_items": [{"description": "Electricity March"}],
        }
    )
    assert "INV-42" in summary
    assert "Acme Power" in summary
    assert "Electricity March" in summary


def test_mock_embedding_provider_prefixes_and_unit_norm() -> None:
    provider = MockEmbeddingProvider(dim=384)
    q_vec = provider.embed_query("electricity bill")
    p_vecs = provider.embed_passages(["electricity bill"])
    assert len(q_vec) == 384
    assert len(p_vecs) == 1
    assert q_vec != p_vecs[0]
    norm = sum(x * x for x in q_vec) ** 0.5
    assert abs(norm - 1.0) < 1e-6


def test_rrf_fuse_combines_and_marks_both() -> None:
    doc_id = uuid.uuid4()
    id_both = uuid.uuid4()
    id_kw = uuid.uuid4()
    id_sem = uuid.uuid4()

    kw_hits = [
        SearchHit(id_both, doc_id, 0.9, "keyword", "kw snip", 1, _fake_invoice(id_both, doc_id)),
        SearchHit(id_kw, doc_id, 0.8, "keyword", "kw only", 1, _fake_invoice(id_kw, doc_id)),
    ]
    sem_hits = [
        SearchHit(id_both, doc_id, 0.95, "semantic", "sem snip", 1, _fake_invoice(id_both, doc_id)),
        SearchHit(id_sem, doc_id, 0.7, "semantic", "sem only", 2, _fake_invoice(id_sem, doc_id)),
    ]

    fused = rrf_fuse(kw_hits, sem_hits, k=60)
    assert fused[0].invoice_id == id_both
    assert fused[0].match_type == "both"
    assert abs(fused[0].score - round(2 / 61, 6)) < 1e-6
    assert {h.match_type for h in fused} == {"both", "keyword", "semantic"}


def test_qdrant_point_id_deterministic_and_store_ops() -> None:
    doc_id = uuid.uuid4()
    p1 = build_point_id(doc_id, "page", "1:0")
    p2 = build_point_id(doc_id, "page", "1:0")
    p3 = build_point_id(doc_id, "page", "1:1")
    assert p1 == p2
    assert p1 != p3

    client = MagicMock()
    client.collection_exists.return_value = True
    store = QdrantStore(Settings(), client=client)
    store.upsert_points([QdrantPointInput(point_id=p1, vector=[0.1] * 384, payload={"k": "v"})])
    client.upsert.assert_called_once()
    store.delete_document(doc_id)
    client.delete.assert_called_once()
