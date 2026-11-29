import httpx
import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import require_api_key
from app.db.session import get_db

health_router = APIRouter(tags=["operations"])
config_router = APIRouter(tags=["operations"])


class HealthResponse(BaseModel):
    status: str


class ReadyResponse(BaseModel):
    status: str
    dependencies: dict[str, str]


class PublicConfigResponse(BaseModel):
    max_file_mb: int
    max_pages: int
    max_sheets: int
    max_sheet_rows: int
    accepted_types: list[str]


async def check_postgres(db: AsyncSession) -> bool:
    try:
        await db.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def check_redis(redis_url: str) -> bool:
    client = aioredis.from_url(redis_url, socket_connect_timeout=2)
    try:
        return bool(await client.ping())
    except Exception:
        return False
    finally:
        await client.aclose()


async def check_qdrant(qdrant_url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{qdrant_url.rstrip('/')}/readyz")
            return resp.status_code == 200
    except Exception:
        return False


@health_router.get("/", response_model=HealthResponse, summary="Root liveness check")
async def root_health() -> HealthResponse:
    return HealthResponse(status="ok")


@health_router.get("/health", response_model=HealthResponse, summary="Liveness check")
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@health_router.get("/ready", response_model=ReadyResponse, summary="Readiness check")
async def ready(
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ReadyResponse:
    pg_ok = await check_postgres(db)
    redis_ok = await check_redis(settings.redis_url)
    qdrant_ok = await check_qdrant(settings.qdrant_url)
    deps = {
        "postgres": "ok" if pg_ok else "error",
        "redis": "ok" if redis_ok else "error",
        "qdrant": "ok" if qdrant_ok else "error",
    }
    all_ok = pg_ok and redis_ok and qdrant_ok
    if not all_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(status="ready" if all_ok else "degraded", dependencies=deps)


@config_router.get(
    "/config/public",
    response_model=PublicConfigResponse,
    dependencies=[Depends(require_api_key)],
    summary="Public non-secret limits for UI",
)
async def public_config(settings: Settings = Depends(get_settings)) -> PublicConfigResponse:
    return PublicConfigResponse(
        max_file_mb=settings.max_file_mb,
        max_pages=settings.max_pages,
        max_sheets=settings.max_sheets,
        max_sheet_rows=settings.max_sheet_rows,
        accepted_types=[".pdf", ".jpg", ".jpeg", ".png", ".tiff", ".tif", ".xlsx", ".xls", ".csv"],
    )
