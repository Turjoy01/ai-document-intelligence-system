from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    DatetimeRange,
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    Range,
    VectorParams,
)

from app.core.config import Settings

_DOCINT_NAMESPACE = uuid.UUID("7f3c8e2a-4d1b-4c6e-9a2f-1b8d4c5e6f70")


def build_point_id(
    document_id: str | uuid.UUID,
    chunk_type: str,
    qualifier: str | int,
) -> str:
    """Deterministic UUIDv5 point ID for idempotent Qdrant upserts."""
    return str(uuid.uuid5(_DOCINT_NAMESPACE, f"{document_id}:{chunk_type}:{qualifier}"))


@dataclass(frozen=True, slots=True)
class QdrantPointInput:
    point_id: str
    vector: list[float]
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class QdrantMatch:
    point_id: str
    score: float
    payload: dict[str, Any]


class QdrantStore:
    """Wrapper around QdrantClient for DocInt's doc_chunks collection."""

    def __init__(self, settings: Settings, client: QdrantClient | None = None) -> None:
        self._collection = settings.qdrant_collection
        self._dim = settings.embedding_dim
        self._client = client or QdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key or None,
            timeout=5,
        )

    def ensure_collection(self) -> None:
        if not self._client.collection_exists(self._collection):
            self._client.create_collection(
                collection_name=self._collection,
                vectors_config=VectorParams(size=self._dim, distance=Distance.COSINE),
            )
        indexes: list[tuple[str, PayloadSchemaType]] = [
            ("document_id", PayloadSchemaType.KEYWORD),
            ("supplier_norm", PayloadSchemaType.KEYWORD),
            ("currency", PayloadSchemaType.KEYWORD),
            ("invoice_date", PayloadSchemaType.DATETIME),
            ("total", PayloadSchemaType.FLOAT),
            ("chunk_type", PayloadSchemaType.KEYWORD),
        ]
        for field_name, schema in indexes:
            self._client.create_payload_index(
                collection_name=self._collection,
                field_name=field_name,
                field_schema=schema,
            )

    def upsert_points(self, points: list[QdrantPointInput]) -> None:
        if not points:
            return
        self.ensure_collection()
        structs = [
            PointStruct(id=p.point_id, vector=p.vector, payload=p.payload) for p in points
        ]
        self._client.upsert(collection_name=self._collection, points=structs)

    def delete_document(self, document_id: str | uuid.UUID) -> None:
        if not self._client.collection_exists(self._collection):
            return
        self._client.delete(
            collection_name=self._collection,
            points_selector=Filter(
                must=[
                    FieldCondition(
                        key="document_id",
                        match=MatchValue(value=str(document_id)),
                    )
                ]
            ),
        )

    def search(
        self,
        query_vector: list[float],
        *,
        limit: int = 20,
        currency: str | None = None,
        supplier_norm: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        amount_min: Decimal | None = None,
        amount_max: Decimal | None = None,
    ) -> list[QdrantMatch]:
        if not self._client.collection_exists(self._collection):
            return []

        must: list[Any] = []
        if currency:
            must.append(FieldCondition(key="currency", match=MatchValue(value=currency.upper())))
        if supplier_norm:
            must.append(
                FieldCondition(key="supplier_norm", match=MatchValue(value=supplier_norm))
            )
        if date_from is not None or date_to is not None:
            must.append(
                FieldCondition(
                    key="invoice_date",
                    range=DatetimeRange(
                        gte=datetime.combine(date_from, time.min, tzinfo=UTC)
                        if date_from
                        else None,
                        lte=datetime.combine(date_to, time.max, tzinfo=UTC)
                        if date_to
                        else None,
                    ),
                )
            )
        if amount_min is not None or amount_max is not None:
            must.append(
                FieldCondition(
                    key="total",
                    range=Range(
                        gte=float(amount_min) if amount_min is not None else None,
                        lte=float(amount_max) if amount_max is not None else None,
                    ),
                )
            )

        q_filter = Filter(must=must) if must else None
        resp = self._client.query_points(
            collection_name=self._collection,
            query=query_vector,
            query_filter=q_filter,
            limit=limit,
            with_payload=True,
        )
        return [
            QdrantMatch(
                point_id=str(pt.id),
                score=float(pt.score),
                payload=dict(pt.payload or {}),
            )
            for pt in resp.points
        ]
