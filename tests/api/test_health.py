"""健康检查接口基线用例：正常、参数异常与权限/来源校验。"""

from fastapi.testclient import TestClient

ALLOWED_ORIGIN = "http://localhost:5173"


def test_health_live_ok(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_ready_reports_database_not_configured(client: TestClient) -> None:
    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "checks": {"database": "not_configured"}}


def test_health_live_rejects_post_method(client: TestClient) -> None:
    response = client.post("/health/live")

    assert response.status_code == 405


def test_cors_preflight_allows_configured_origin(client: TestClient) -> None:
    response = client.options(
        "/health/live",
        headers={"Origin": ALLOWED_ORIGIN, "Access-Control-Request-Method": "GET"},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


def test_cors_preflight_rejects_unknown_origin(client: TestClient) -> None:
    response = client.options(
        "/health/live",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"},
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_unknown_path_returns_not_found(client: TestClient) -> None:
    response = client.get("/no-such-endpoint")

    assert response.status_code == 404
