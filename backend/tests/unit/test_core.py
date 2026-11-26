from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app


def test_settings_defaults() -> None:
    s = get_settings()
    assert s.max_file_mb == 100
    assert s.pdf_chunk_size == 25
    assert s.llm_provider == "mock"


def test_health_endpoint() -> None:
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_auth_required_and_problem_json() -> None:
    client = TestClient(app)
    resp = client.get("/api/v1/config/public")
    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith("application/problem+json")
    body = resp.json()
    assert body["error_code"] == "UNAUTHORIZED"
    assert body["status"] == 401

    resp_ok = client.get("/api/v1/config/public", headers={"X-API-Key": get_settings().api_key})
    assert resp_ok.status_code == 200
    assert resp_ok.json()["max_file_mb"] == 100
