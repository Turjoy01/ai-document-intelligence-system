from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.db.session import get_db
from app.main import app


@pytest.mark.asyncio
async def test_health() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_ready_all_healthy() -> None:
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    try:
        with (
            patch("app.api.v1.health.check_postgres", new=AsyncMock(return_value=True)),
            patch("app.api.v1.health.check_redis", new=AsyncMock(return_value=True)),
            patch("app.api.v1.health.check_qdrant", new=AsyncMock(return_value=True)),
        ):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.get("/ready")
                assert resp.status_code == 200
                assert resp.json() == {
                    "status": "ready",
                    "dependencies": {"postgres": "ok", "redis": "ok", "qdrant": "ok"},
                }
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_ready_degraded() -> None:
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    try:
        with (
            patch("app.api.v1.health.check_postgres", new=AsyncMock(return_value=True)),
            patch("app.api.v1.health.check_redis", new=AsyncMock(return_value=False)),
            patch("app.api.v1.health.check_qdrant", new=AsyncMock(return_value=True)),
        ):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.get("/ready")
                assert resp.status_code == 503
                assert resp.json()["status"] == "degraded"
                assert resp.json()["dependencies"]["redis"] == "error"
    finally:
        app.dependency_overrides.clear()
