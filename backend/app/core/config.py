from decimal import Decimal
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    api_key: str = Field(default="dev-docint-secret-key-change-me")
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://docint:docint@postgres:5432/docint"
    database_url_sync: str = "postgresql+psycopg://docint:docint@postgres:5432/docint"
    redis_url: str = "redis://redis:6379/0"
    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str = ""
    qdrant_collection: str = "doc_chunks"

    storage_dir: str = "/data/blobs"
    max_file_mb: int = 100
    max_pages: int = 1200
    max_pixels: int = 50_000_000
    max_sheets: int = 30
    max_sheet_rows: int = 100_000
    max_failed_page_ratio: float = 0.5

    pdf_chunk_size: int = 25
    native_min_chars: int = 40
    native_max_garbage_ratio: float = 0.3
    ocr_langs: str = "eng+ben"
    ocr_default_dpi: int = 300
    ocr_huge_page_dpi: int = 200
    ocr_page_timeout_sec: int = 60

    llm_provider: str = "mock"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    llm_max_concurrency: int = 4
    llm_rpm: int = 60
    llm_timeout_sec: int = 45
    llm_max_span_chars: int = 24_000
    embedding_provider: str = "local"
    embedding_model: str = "intfloat/multilingual-e5-small"
    embedding_dim: int = 384

    abs_tol: Decimal = Decimal("0.01")
    max_tax_rate: Decimal = Decimal("0.30")
    review_conf_threshold: float = 0.80

    rate_limit_default: str = "120/minute"
    rate_limit_upload: str = "30/minute"
    rate_limit_search: str = "60/minute"


@lru_cache
def get_settings() -> Settings:
    return Settings()
