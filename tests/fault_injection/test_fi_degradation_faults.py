"""FI-07~FI-09：降级、市场真实性与依赖不可用故障注入（P4-16，EV-05/EV-07/EV-11）。

- FI-07：大模型超时/熔断切换备用模型、Embedding 失败关键词降级、WebSocket 断线补发与快照；
- FI-08：空样本、少量样本、陈旧样本与正常样本的市场真实性规则；
- FI-09：数据库/Redis 不可用时的健康检查与业务接口 50301，不阻断进程存活。
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest
from api_support import (
    ApiEnv,
    InMemoryKnowledgeStore,
    auth_header,
    default_seeds,
    demo_chunks,
)
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.errors import ApiError
from app.llm.gateway import LLMGateway, LLMGatewayError
from app.main import create_app
from app.services.knowledge import KnowledgeService
from app.services.ws_events import (
    InMemoryEventBus,
    ProgressSnapshot,
    WsEventPublisher,
    publish_snapshot,
)


# ---------------------------------------------------------------------------
# FI-07 大模型 / Embedding / WebSocket 降级
# ---------------------------------------------------------------------------
def _completion(model: str, content: str = "结构化结果") -> dict:
    return {
        "model": model,
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def test_fi07_llm_primary_failure_switches_to_fallback_model() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode("utf-8")
        model = (
            "primary" if '"model":"primary"' in body.replace(" ", "") else "fallback"
        )
        calls.append(model)
        if model == "primary":
            return httpx.Response(
                503, json={"error": {"code": "1305", "message": "服务繁忙"}}
            )
        return httpx.Response(200, json=_completion(model, "已切换备用模型生成"))

    async def no_sleep(seconds: float) -> None:
        return None

    gateway = LLMGateway(
        base_url="https://llm.example/v1",
        api_key="test-key",
        text_models=("primary", "fallback"),
        max_attempts=2,
        sleep=no_sleep,
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(
        gateway.chat_text([{"role": "user", "content": "生成改进建议"}])
    )
    assert result.model == "fallback"
    assert result.used_fallback is True
    assert result.attempts == 3
    assert result.content == "已切换备用模型生成"
    assert calls == ["primary", "primary", "fallback"]


def test_fi07_llm_all_timeouts_raise_without_fabricated_content() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("模型读取超时", request=request)

    async def no_sleep(seconds: float) -> None:
        return None

    gateway = LLMGateway(
        base_url="https://llm.example/v1",
        api_key="test-key",
        text_models=("model-a", "model-b"),
        max_attempts=2,
        sleep=no_sleep,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMGatewayError) as exc_info:
        asyncio.run(gateway.chat_text([{"role": "user", "content": "生成改进建议"}]))
    assert attempts == 4
    assert exc_info.value.attempts == 4
    assert exc_info.value.last_status is None
    assert "共尝试 4 次" in str(exc_info.value)


def test_fi07_embedding_failure_degrades_to_keyword_search_with_flag() -> None:
    class BrokenEmbedder:
        async def embed_query(self, text: str) -> list[float]:
            raise RuntimeError("Embedding 服务不可用")

    store = InMemoryKnowledgeStore(demo_chunks())
    service = KnowledgeService(store, embedder=BrokenEmbedder())
    principal = SimpleNamespace(user=SimpleNamespace(id=1, role="inheritor"))

    result = asyncio.run(
        service.search(
            principal, query="青花瓷 分水技法", craft_type="ceramic", top_k=3
        )
    )
    assert result["degraded"] is True
    assert result["total"] >= 1
    assert result["items"][0]["title"] == "青花瓷分水技法"
    assert result["items"][0]["source_url"].startswith("https://example.com/doc/")
    assert all(
        {"doc_id", "title", "snippet", "source", "source_url", "similarity"}
        <= set(item)
        for item in result["items"]
    )


def test_fi07_keyword_fallback_unavailable_returns_50301() -> None:
    class BrokenEmbedder:
        async def embed_query(self, text: str) -> list[float]:
            raise RuntimeError("Embedding 服务不可用")

    class BrokenStore:
        async def vector_search(self, **kwargs):
            raise RuntimeError("向量库不可用")

        async def list_chunks(self, **kwargs):
            raise RuntimeError("关键词降级也不可用")

        async def get_doc(self, doc_id: int):
            return None

    service = KnowledgeService(BrokenStore(), embedder=BrokenEmbedder())
    principal = SimpleNamespace(user=SimpleNamespace(id=1, role="inheritor"))
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.search(principal, query="青花瓷 分水技法", craft_type="ceramic")
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == 50301


def test_fi07_websocket_disconnect_compensation_via_replay_and_snapshot() -> None:
    bus = InMemoryEventBus(max_events=2)
    publisher = WsEventPublisher(
        bus, clock=lambda: datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
    )

    async def scenario() -> None:
        last_seen = 0
        async with bus.subscribe("agent:7") as stream:
            iterator = stream.__aiter__()
            first = await publisher.progress(
                session_id=7,
                task_id=11,
                status="active",
                phase="analyzing",
                current_step="读取主图",
                progress=0.1,
            )
            first_event = await iterator.__anext__()
            assert first["sequence"] == 1 and first_event["sequence"] == 1
            last_seen = first_event["sequence"]

        # 断线期间持续发布，事件窗口仅保留最近 2 条（存在缺口）
        await publisher.progress(
            session_id=7,
            task_id=11,
            status="active",
            phase="analyzing",
            current_step="风格识别",
            progress=0.4,
        )
        await publisher.progress(
            session_id=7,
            task_id=11,
            status="active",
            phase="analyzing",
            current_step="生成报告",
            progress=0.7,
        )
        await publisher.progress(
            session_id=7,
            task_id=11,
            status="active",
            phase="completed",
            current_step="已完成",
            progress=1.0,
        )
        oldest = await bus.oldest_sequence("agent:7")
        assert oldest == 3 and oldest > last_seen + 1  # 序号 2 已被裁剪，判定存在缺口

        # 重连后先按 last_seen 补拉（仅能拿到保留窗口内的事件）
        replayed = await bus.read_after("agent:7", last_seen)
        assert [item["sequence"] for item in replayed] == [3, 4]

        # 缺口存在时补发当前进度快照，前端据此恢复权威状态
        snapshot_event = await publish_snapshot(
            publisher,
            ProgressSnapshot(
                session_id=7,
                task_id=11,
                status="completed",
                phase="completed",
                current_step="已完成",
                progress=1.0,
                total_tokens=300,
                total_latency=8.5,
            ),
        )
        assert snapshot_event["sequence"] == 5
        assert snapshot_event["type"] == "progress"
        assert (
            snapshot_event["progress"] == 1.0 and snapshot_event["phase"] == "completed"
        )
        latest = await bus.read_after("agent:7", snapshot_event["sequence"] - 1)
        assert len(latest) == 1 and latest[0]["event_id"] == snapshot_event["event_id"]

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# FI-08 市场真实性
# ---------------------------------------------------------------------------
def _trends(env: ApiEnv) -> dict:
    _, token = env.register_buyer(1)
    response = env.client.get(
        "/api/v1/market/trends",
        params={"craft_type": "ceramic", "time_range": "6m"},
        headers=auth_header(token),
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_fi08_empty_market_sample_returns_no_conclusion() -> None:
    env = ApiEnv(seeds=[])
    try:
        data = _trends(env)
        assert data["sample_count"] == 0
        assert data["demand_level"] is None
        assert data["price_range"] == {
            "min": None,
            "max": None,
            "median": None,
            "q1": None,
            "q3": None,
        }
        assert "暂无可用静态样本" in data["trend_summary"]
        assert data["hot_styles"] == [] and data["sources"] == []
        assert data["data_deadline"] == "2026-12-14"
        assert "非实时行情" in data["disclaimer"]
    finally:
        env.close()


def test_fi08_small_sample_only_shows_range_without_demand_level() -> None:
    env = ApiEnv(seeds=default_seeds()[:3])
    try:
        data = _trends(env)
        assert data["sample_count"] == 3
        assert data["demand_level"] is None
        assert "低于最小样本量" in data["trend_summary"]
        assert (
            data["price_range"]["min"] == "100.00"
            and data["price_range"]["max"] == "300.00"
        )
        assert len(data["sources"]) == 3
    finally:
        env.close()


def test_fi08_stale_samples_excluded_from_window() -> None:
    stale_seeds = [
        replace(seed, collected_at=date(2025, 1, 1)) for seed in default_seeds()
    ]
    env = ApiEnv(seeds=stale_seeds)
    try:
        data = _trends(env)
        assert data["sample_count"] == 0
        assert data["demand_level"] is None
        assert "暂无可用静态样本" in data["trend_summary"]
    finally:
        env.close()


def test_fi08_normal_sample_is_traceable_with_deadline_and_disclaimer() -> None:
    env = ApiEnv(seeds=default_seeds())
    try:
        data = _trends(env)
        assert data["sample_count"] == 6
        assert data["demand_level"] is not None
        assert "基于 6 条人工整理静态样本" in data["trend_summary"]
        assert "2026-12-14" in data["trend_summary"]
        assert data["data_deadline"] == "2026-12-14"
        assert "非实时行情" in data["disclaimer"]
        assert len(data["sources"]) == 6
        assert all(
            item["source_url"].startswith("https://example.com/")
            for item in data["sources"]
        )
        assert all(item["collected_at"] == "2026-12-10" for item in data["sources"])
        assert data["price_range"]["median"] == "350.00"
        assert set(data["hot_styles"][0]) == {"code", "sample_count"}
    finally:
        env.close()


def test_fi08_pricing_without_analysis_or_market_samples_is_guarded() -> None:
    env = ApiEnv(seeds=[], has_analysis=False)
    try:
        _, token = env.register_inheritor(1)
        response = env.client.post(
            "/api/v1/market/pricing",
            json={"work_id": 1, "material_cost": "100", "hours_spent": "10"},
            headers=auth_header(token),
        )
        # 未分析作品无法给出定价建议（40903），不编造统计
        assert response.status_code == 409 and response.json()["code"] == 40903
    finally:
        env.close()


# ---------------------------------------------------------------------------
# FI-09 数据库 / Redis 依赖不可用
# ---------------------------------------------------------------------------
def test_fi09_database_unavailable_degrades_safely() -> None:
    settings = Settings(
        _env_file=None,
        app_env="test",
        cors_origins="http://localhost:5173",
        database_url=None,
        redis_url="redis://127.0.0.1:6399/0",  # 指向无监听端口，验证 Redis 客户端为惰性连接
    )
    with TestClient(create_app(settings)) as client:
        live = client.get("/health/live")
        assert live.status_code == 200 and live.json() == {"status": "ok"}

        ready = client.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json() == {
            "status": "unavailable",
            "checks": {"database": "not_configured"},
        }

        trends = client.get("/api/v1/market/trends", params={"craft_type": "ceramic"})
        assert trends.status_code == 503 and trends.json()["code"] == 50301

        works = client.get("/api/v1/works")
        assert works.status_code == 503 and works.json()["code"] == 50301

        knowledge = client.get("/api/v1/knowledge/search", params={"query": "青花瓷"})
        assert knowledge.status_code == 503 and knowledge.json()["code"] == 50301

        # 进程仍可返回健康状态，依赖恢复后新请求按配置重新连接（不存在进程级熔断残留）
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 503


def test_fi09_unconfigured_database_ws_ticket_fails_closed() -> None:
    settings = Settings(
        _env_file=None,
        app_env="test",
        cors_origins="http://localhost:5173",
        jwt_secret_key="test-secret",
        database_url=None,
    )
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/ws/tickets",
            json={"channel_type": "agent_session", "resource_id": 1},
        )
        # 数据库未配置时，鉴权依赖先于业务校验失败并返回 50301；不得混入 401 等鉴权语义。
        assert response.status_code == 503
        assert response.json()["code"] == 50301
        assert response.json()["errors"] == []
