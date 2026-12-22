"""P3-12 幂等键/对象级权限与 P3-13 指标/结构化日志测试。"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.errors import ApiError
from app.core.idempotency import (
    IdempotencyService,
    InMemoryIdempotencyStore,
    canonical_request_hash,
    validate_idempotency_key,
)
from app.core.observability import JsonFormatter, MetricsRegistry, configure_logging
from app.core.permissions import is_public_work, require_inheritor, require_owner, require_role
from app.main import create_app


def _principal(role: str = "inheritor", user_id: int = 1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def test_permissions_roles_and_object_ownership() -> None:
    with pytest.raises(ApiError) as exc_info:
        require_role(_principal("buyer"), "inheritor", "admin")
    assert exc_info.value.code == 40301

    with pytest.raises(ApiError) as exc_info:
        require_inheritor(_principal("buyer"))
    assert exc_info.value.code == 40301

    with pytest.raises(ApiError) as exc_info:
        require_inheritor(_principal("inheritor"), certified=False)
    assert exc_info.value.code == 40302

    require_owner(_principal("inheritor", 7), owner_user_id=7)
    require_owner(_principal("admin", 1), owner_user_id=7)
    with pytest.raises(ApiError) as exc_info:
        require_owner(_principal("inheritor", 8), owner_user_id=7)
    assert exc_info.value.code == 40303
    with pytest.raises(ApiError) as exc_info:
        require_owner(_principal("buyer", 8), owner_user_id=7, hidden=True)
    assert exc_info.value.code == 40401

    assert is_public_work("published", "not_required") is True
    assert is_public_work("published", "approved") is True
    assert is_public_work("published", "pending") is False
    assert is_public_work("draft", "not_required") is False


def test_idempotency_key_validation_and_canonical_hash() -> None:
    assert validate_idempotency_key("order-2026:abc_1") == "order-2026:abc_1"
    for bad in (None, "", "  ", "has space", "k" * 129, "中文键"):
        with pytest.raises(ApiError) as exc_info:
            validate_idempotency_key(bad)
        assert exc_info.value.code == 40001
    assert canonical_request_hash({"b": 1, "a": 2}) == canonical_request_hash({"a": 2, "b": 1})
    assert canonical_request_hash({"a": 1}) != canonical_request_hash({"a": 2})


def test_idempotency_replay_conflict_and_processing_guard() -> None:
    clock = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)

    async def scenario() -> None:
        service = IdempotencyService(InMemoryIdempotencyStore(), clock=lambda: clock)
        first = await service.begin(
            user_id=1, method="POST", route="/api/v1/works", key="k-1", payload={"title": "青花瓷瓶"}
        )
        assert first is None
        body = {"code": 0, "message": "success", "data": {"id": 10}, "request_id": "r1"}
        await service.complete(user_id=1, method="POST", route="/api/v1/works", key="k-1", status_code=201, body=body)
        replay = await service.begin(
            user_id=1, method="POST", route="/api/v1/works", key="k-1", payload={"title": "青花瓷瓶"}
        )
        assert replay is not None and replay.status_code == 201 and replay.body == body

        with pytest.raises(ApiError) as exc_info:
            await service.begin(user_id=1, method="POST", route="/api/v1/works", key="k-1", payload={"title": "别的"})
        assert exc_info.value.code == 40901

        # 其他用户或其他路由不受同一键影响
        assert (
            await service.begin(
                user_id=2, method="POST", route="/api/v1/works", key="k-1", payload={"title": "青花瓷瓶"}
            )
            is None
        )
        assert (
            await service.begin(
                user_id=1, method="POST", route="/api/v1/works", key="k-1", payload={"title": "青花瓷瓶"}
            )
            is not None
        )

        # 仍在 processing 的相同请求不允许并发重入
        await service.begin(user_id=1, method="POST", route="/api/v1/publish/drafts", key="k-2", payload={"title": "x"})
        with pytest.raises(ApiError) as exc_info:
            await service.begin(
                user_id=1, method="POST", route="/api/v1/publish/drafts", key="k-2", payload={"title": "x"}
            )
        assert exc_info.value.code == 40901

        # 过期记录允许重新使用（内存实现按当前时间判断，直接构造过期时间验证）
        store = InMemoryIdempotencyStore()
        expired_service = IdempotencyService(store, clock=lambda: clock - timedelta(days=2))
        assert (
            await expired_service.begin(
                user_id=3, method="POST", route="/api/v1/works", key="k-old", payload={"title": "a"}
            )
            is None
        )
        assert (
            await service.begin(user_id=3, method="POST", route="/api/v1/works", key="k-old", payload={"title": "a"})
            is None
        )

    asyncio.run(scenario())


def test_metrics_registry_and_endpoint() -> None:
    registry = MetricsRegistry()
    registry.observe_http(method="GET", route="/health/live", status=200, duration_seconds=0.02)
    registry.observe_llm(
        provider="zhipu-free",
        model="glm-4-flash-250414",
        success=True,
        usage={"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
        cost=0.0,
        price_version="free-v1",
    )
    text = registry.render()
    assert 'http_requests_total{method="GET",route="/health/live",status="200"} 1' in text
    assert 'llm_calls_total{model="glm-4-flash-250414",provider="zhipu-free",result="success"} 1' in text
    assert 'llm_tokens_total{kind="total_tokens",model="glm-4-flash-250414",provider="zhipu-free"} 20' in text
    assert "http_request_duration_seconds_bucket" in text

    app = create_app()
    client = TestClient(app)
    live = client.get("/health/live")
    assert live.status_code == 200
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "http_requests_total" in response.text
    assert 'route="/health/live"' in response.text


def test_json_formatter_outputs_structured_fields() -> None:
    logger = configure_logging(level="INFO", logger_name="heritagelink.test")
    record = logger.makeRecord(
        logger.name, logging.INFO, __file__, 1, "request handled", (), None, extra={"request_id": "abc", "status": 200}
    )
    payload = json.loads(JsonFormatter().format(record))
    assert payload["message"] == "request handled"
    assert payload["request_id"] == "abc"
    assert payload["status"] == 200
    assert payload["level"] == "INFO"
