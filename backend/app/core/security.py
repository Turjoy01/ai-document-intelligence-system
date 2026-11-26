import hmac

from fastapi import Security
from fastapi.security import APIKeyHeader

from app.core.config import get_settings
from app.core.errors import UnauthorizedError

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def require_api_key(api_key: str | None = Security(api_key_header)) -> str:
    """Validate static X-API-Key header using constant-time comparison."""
    expected = get_settings().api_key
    if not api_key or not hmac.compare_digest(api_key, expected):
        raise UnauthorizedError("Invalid or missing X-API-Key")
    return api_key
