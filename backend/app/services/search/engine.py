from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import Select, case, desc, exists, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import DocumentPage, Invoice, ReviewStatus, ValidationIssue
from app.services.ai.normalizers import normalize_supplier
from app.services.search.embeddings import EmbeddingProvider, get_embedding_provider
from app.services.search.qdrant_store import QdrantMatch, QdrantStore

logger = logging.getLogger(__name__)

SearchMode = Literal["keyword", "semantic", "hybrid"]
MatchType = Literal["keyword", "semantic", "both"]


@dataclass(frozen=True, slots=True)
class SearchFilters:
    q: str | None = None
    mode: SearchMode = "hybrid"
    supplier: str | None = None
    invoice_number: str | None = None
    currency: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    status: ReviewStatus | None = None
    has_issues: bool | None = None
    rule_code: str | None = None


@dataclass(frozen=True, slots=True)
class SearchHit:
    invoice_id: uuid.UUID
    document_id: uuid.UUID
    score: float
    match_type: MatchType
    snippet: str | None
    page: int | None
    invoice: Invoice


def rrf_fuse(
    keyword_hits: list[SearchHit],
    semantic_hits: list[SearchHit],
    *,
    k: int = 60,
) -> list[SearchHit]:
    """Reciprocal Rank Fusion (k=60) over keyword and semantic ranked lists."""
    scores: dict[uuid.UUID, float] = {}
    kw_by_id: dict[uuid.UUID, SearchHit] = {}
    sem_by_id: dict[uuid.UUID, SearchHit] = {}

    for rank, hit in enumerate(keyword_hits, start=1):
        scores[hit.invoice_id] = scores.get(hit.invoice_id, 0.0) + 1.0 / (k + rank)
        kw_by_id[hit.invoice_id] = hit

    for rank, hit in enumerate(semantic_hits, start=1):
        scores[hit.invoice_id] = scores.get(hit.invoice_id, 0.0) + 1.0 / (k + rank)
        sem_by_id[hit.invoice_id] = hit

    fused: list[SearchHit] = []
    for inv_id, rrf_score in sorted(scores.items(), key=lambda x: x[1], reverse=True):
        kw = kw_by_id.get(inv_id)
        sem = sem_by_id.get(inv_id)
        if kw is not None and sem is not None:
            fused.append(
                SearchHit(
                    invoice_id=inv_id,
                    document_id=kw.document_id,
                    score=round(rrf_score, 6),
                    match_type="both",
                    snippet=kw.snippet or sem.snippet,
                    page=kw.page or sem.page,
                    invoice=kw.invoice,
                )
            )
        elif kw is not None:
            fused.append(
                SearchHit(
                    invoice_id=inv_id,
                    document_id=kw.document_id,
                    score=round(rrf_score, 6),
                    match_type="keyword",
                    snippet=kw.snippet,
                    page=kw.page,
                    invoice=kw.invoice,
                )
            )
        elif sem is not None:
            fused.append(
                SearchHit(
                    invoice_id=inv_id,
                    document_id=sem.document_id,
                    score=round(rrf_score, 6),
                    match_type="semantic",
                    snippet=sem.snippet,
                    page=sem.page,
                    invoice=sem.invoice,
                )
            )
    return fused


def apply_invoice_filters(
    stmt: Select[tuple[Invoice]],
    filters: SearchFilters,
) -> Select[tuple[Invoice]]:
    """Apply structured filters to an Invoice SELECT statement."""
    if filters.supplier:
        pat = f"%{filters.supplier}%"
        stmt = stmt.where(
            or_(
                Invoice.supplier_name.ilike(pat),
                func.similarity(func.coalesce(Invoice.supplier_name, ""), filters.supplier) > 0.2,
            )
        )
    if filters.invoice_number:
        pat = f"%{filters.invoice_number}%"
        stmt = stmt.where(
            or_(
                Invoice.invoice_number.ilike(pat),
                func.similarity(
                    func.coalesce(Invoice.invoice_number, ""), filters.invoice_number
                )
                > 0.25,
            )
        )
    if filters.currency:
        stmt = stmt.where(Invoice.currency == filters.currency.upper())
    if filters.date_from is not None:
        stmt = stmt.where(Invoice.invoice_date >= filters.date_from)
    if filters.date_to is not None:
        stmt = stmt.where(Invoice.invoice_date <= filters.date_to)
    if filters.amount_min is not None:
        stmt = stmt.where(Invoice.total >= filters.amount_min)
    if filters.amount_max is not None:
        stmt = stmt.where(Invoice.total <= filters.amount_max)
    if filters.status is not None:
        stmt = stmt.where(Invoice.review_status == filters.status)
    if filters.has_issues is True:
        stmt = stmt.where(
            exists(
                select(ValidationIssue.id).where(
                    ValidationIssue.invoice_id == Invoice.id,
                    ValidationIssue.resolved.is_(False),
                )
            )
        )
    elif filters.has_issues is False:
        stmt = stmt.where(
            ~exists(
                select(ValidationIssue.id).where(
                    ValidationIssue.invoice_id == Invoice.id,
                    ValidationIssue.resolved.is_(False),
                )
            )
        )
    if filters.rule_code:
        stmt = stmt.where(
            exists(
                select(ValidationIssue.id).where(
                    ValidationIssue.invoice_id == Invoice.id,
                    ValidationIssue.rule_code == filters.rule_code,
                    ValidationIssue.resolved.is_(False),
                )
            )
        )
    return stmt


async def keyword_search(
    db: AsyncSession,
    filters: SearchFilters,
    *,
    limit: int = 50,
) -> list[SearchHit]:
    stmt = select(Invoice)
    stmt = apply_invoice_filters(stmt, filters)

    if filters.q and filters.q.strip():
        q_text = filters.q.strip()
        tsq = func.plainto_tsquery("simple", q_text)
        page_match = exists(
            select(DocumentPage.id).where(
                DocumentPage.document_id == Invoice.document_id,
                DocumentPage.text_tsv.op("@@")(tsq),
                or_(Invoice.page_start.is_(None), DocumentPage.page_number >= Invoice.page_start),
                or_(Invoice.page_end.is_(None), DocumentPage.page_number <= Invoice.page_end),
            )
        )
        stmt = stmt.where(
            or_(
                Invoice.search_tsv.op("@@")(tsq),
                page_match,
                Invoice.supplier_name.ilike(f"%{q_text}%"),
                Invoice.invoice_number.ilike(f"%{q_text}%"),
                Invoice.customer_name.ilike(f"%{q_text}%"),
            )
        )
        rank_expr = (
            func.ts_rank_cd(Invoice.search_tsv, tsq)
            + case((page_match, literal(0.25)), else_=literal(0.0))
            + func.similarity(func.coalesce(Invoice.supplier_name, ""), q_text) * literal(0.5)
        ).label("kw_score")

        snippet_subq = (
            select(
                func.ts_headline(
                    "simple",
                    func.coalesce(DocumentPage.text, ""),
                    tsq,
                    "MaxWords=24, MinWords=8, ShortWord=2",
                )
            )
            .where(
                DocumentPage.document_id == Invoice.document_id,
                DocumentPage.text_tsv.op("@@")(tsq),
            )
            .order_by(DocumentPage.page_number.asc())
            .limit(1)
            .scalar_subquery()
        )
        full_stmt = (
            stmt.add_columns(rank_expr, snippet_subq.label("snippet"))
            .order_by(desc("kw_score"), Invoice.created_at.desc())
            .limit(limit)
        )
        rows = (await db.execute(full_stmt)).all()
        return [
            SearchHit(
                invoice_id=inv.id,
                document_id=inv.document_id,
                score=float(score or 0.0),
                match_type="keyword",
                snippet=snippet
                or f"{inv.supplier_name or ''} {inv.invoice_number or ''}".strip()
                or None,
                page=inv.page_start,
                invoice=inv,
            )
            for inv, score, snippet in rows
        ]

    stmt = stmt.order_by(Invoice.created_at.desc()).limit(limit)
    invoices = list((await db.scalars(stmt)).all())
    return [
        SearchHit(
            invoice_id=inv.id,
            document_id=inv.document_id,
            score=1.0,
            match_type="keyword",
            snippet=f"{inv.supplier_name or ''} {inv.invoice_number or ''}".strip() or None,
            page=inv.page_start,
            invoice=inv,
        )
        for inv in invoices
    ]


async def semantic_search(
    db: AsyncSession,
    filters: SearchFilters,
    settings: Settings,
    *,
    limit: int = 50,
    embedder: EmbeddingProvider | None = None,
    qdrant: QdrantStore | None = None,
) -> list[SearchHit]:
    if not filters.q or not filters.q.strip():
        return []

    provider = embedder or get_embedding_provider(settings)
    store = qdrant or QdrantStore(settings)
    query_vec = await asyncio.to_thread(provider.embed_query, filters.q.strip())
    supplier_norm = normalize_supplier(filters.supplier) if filters.supplier else None

    try:
        matches: list[QdrantMatch] = await asyncio.to_thread(
            store.search,
            query_vec,
            limit=limit * 2,
            currency=filters.currency,
            supplier_norm=supplier_norm,
            date_from=filters.date_from,
            date_to=filters.date_to,
            amount_min=filters.amount_min,
            amount_max=filters.amount_max,
        )
    except Exception as exc:
        logger.warning("Qdrant semantic search unavailable", extra={"error": str(exc)})
        return []

    if not matches:
        return []

    doc_ids: list[uuid.UUID] = []
    inv_ids: list[uuid.UUID] = []
    for m in matches:
        if raw_inv := m.payload.get("invoice_id"):
            inv_ids.append(uuid.UUID(str(raw_inv)))
        elif raw_doc := m.payload.get("document_id"):
            doc_ids.append(uuid.UUID(str(raw_doc)))

    stmt = select(Invoice).where(
        or_(
            Invoice.id.in_(inv_ids) if inv_ids else literal(False),
            Invoice.document_id.in_(doc_ids) if doc_ids else literal(False),
        )
    )
    stmt = apply_invoice_filters(stmt, filters)
    invoices = list((await db.scalars(stmt)).all())

    by_inv_id = {inv.id: inv for inv in invoices}
    by_doc_id: dict[uuid.UUID, list[Invoice]] = {}
    for inv in invoices:
        by_doc_id.setdefault(inv.document_id, []).append(inv)

    hits: list[SearchHit] = []
    seen_inv: set[uuid.UUID] = set()
    for m in matches:
        matched_inv: Invoice | None = None
        if raw_inv := m.payload.get("invoice_id"):
            matched_inv = by_inv_id.get(uuid.UUID(str(raw_inv)))
        elif raw_doc := m.payload.get("document_id"):
            candidates = by_doc_id.get(uuid.UUID(str(raw_doc)), [])
            page_no = m.payload.get("page_number")
            for c in candidates:
                if (
                    page_no is not None
                    and c.page_start is not None
                    and c.page_end is not None
                    and c.page_start <= int(page_no) <= c.page_end
                ):
                    matched_inv = c
                    break
            if matched_inv is None and candidates:
                matched_inv = candidates[0]

        if matched_inv is None or matched_inv.id in seen_inv:
            continue
        seen_inv.add(matched_inv.id)
        page_val = m.payload.get("page_number")
        hits.append(
            SearchHit(
                invoice_id=matched_inv.id,
                document_id=matched_inv.document_id,
                score=round(m.score, 6),
                match_type="semantic",
                snippet=str(m.payload.get("text_preview") or "") or None,
                page=int(page_val) if page_val is not None else matched_inv.page_start,
                invoice=matched_inv,
            )
        )
        if len(hits) >= limit:
            break
    return hits


async def hybrid_search(
    db: AsyncSession,
    filters: SearchFilters,
    settings: Settings,
    *,
    limit: int = 50,
    offset: int = 0,
    embedder: EmbeddingProvider | None = None,
    qdrant: QdrantStore | None = None,
) -> tuple[list[SearchHit], int | None]:
    fetch_limit = min(200, offset + limit + 25)
    if filters.mode == "keyword" or not filters.q or not filters.q.strip():
        hits = await keyword_search(db, filters, limit=fetch_limit)
    elif filters.mode == "semantic":
        hits = await semantic_search(
            db, filters, settings, limit=fetch_limit, embedder=embedder, qdrant=qdrant
        )
    else:
        kw_hits = await keyword_search(db, filters, limit=fetch_limit)
        sem_hits = await semantic_search(
            db, filters, settings, limit=fetch_limit, embedder=embedder, qdrant=qdrant
        )
        hits = rrf_fuse(kw_hits, sem_hits, k=60)

    page = hits[offset : offset + limit]
    next_offset = offset + limit if len(hits) > offset + limit else None
    return page, next_offset
