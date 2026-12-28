"""健康检查接口测试。"""

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.session import Database
from app.main import create_app


def _make_client(database_url: str | None = None) -> TestClient:
    settings = Settings(_env_file=None, app_env="test", database_url=database_url)
    return TestClient(create_app(settings))


def test_health_live() -> None:
    with _make_client() as client:
        response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_aliases_under_api_v1() -> None:
    with _make_client() as client:
        live = client.get("/api/v1/health/live")
        ready = client.get("/api/v1/health/ready")
    assert live.status_code == 200 and live.json() == {"status": "ok"}
    assert ready.status_code == 503
    assert ready.json()["status"] == "unavailable"


def test_health_ready_reports_database_not_configured() -> None:
    with _make_client() as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "checks": {"database": "not_configured"}}


def test_health_ready_ok_when_database_ping_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_ping(self: Database) -> None:
        return None

    monkeypatch.setattr(Database, "ping", fake_ping)
    with _make_client("postgresql+psycopg://user:pass@localhost:5432/heritagelink") as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok"}}


def test_health_ready_reports_database_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing_ping(self: Database) -> None:
        raise ConnectionError("database down")

    monkeypatch.setattr(Database, "ping", failing_ping)
    with _make_client("postgresql+psycopg://user:pass@localhost:5432/heritagelink") as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "checks": {"database": "unreachable"}}


def test_cors_allows_configured_origin() -> None:
    with _make_client() as client:
        response = client.options(
            "/health/live",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
