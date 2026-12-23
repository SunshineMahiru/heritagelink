"""P3-12 高成本任务配额与 P3-13 LLM 指标接入测试。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from app.agent.handlers import AgentToolHandlers, LLMUnavailable
from app.core.errors import ApiError
from app.core.observability import MetricsRegistry
from app.core.rate_limit import InMemoryRateLimiter
from app.llm.gateway import LLMResult
from app.llm.router import MultiProviderGateway, parse_provider_configs
from app.schemas.works import WorkCreateRequest
from app.services.quota import TaskQuotaService
from app.services.works import WorksService
from tests.test_works import InMemoryWorksStore

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _principal(user_id: int = 1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role="inheritor"))


def test_task_quota_hourly_limit_and_concurrency() -> None:
    now = {"value": 1000.0}
    limiter = InMemoryRateLimiter(clock=lambda: now["value"])
    active = {"count": 0}

    async def active_counter(user_id: int) -> int:
        assert user_id in {7, 8}
        return active["count"]

    quota = TaskQuotaService(limiter, active_counter)

    async def scenario() -> None:
        await quota.check(7)
        for _ in range(30):
            await quota.record(7)
        with pytest.raises(ApiError) as exc_info:
            await quota.check(7)
        assert exc_info.value.status_code == 429 and exc_info.value.code == 42901
        assert "Retry-After" in exc_info.value.headers

        # 窗口推进后恢复
        now["value"] += 3601
        await quota.check(7)

        # 并发上限 3
        active["count"] = 3
        with pytest.raises(ApiError) as exc_info:
            await quota.check(8)
        assert exc_info.value.status_code == 409 and exc_info.value.code == 40903
        active["count"] = 2
        await quota.check(8)

    asyncio.run(scenario())


def test_works_create_hourly_quota_only_counts_success() -> None:
    limiter = InMemoryRateLimiter(clock=lambda: 1000.0)
    payload = WorkCreateRequest(
        title="青花瓷瓶",
        description="手工绘制",
        craft_type="ceramic",
        sub_type="blue_and_white",
        style_tags=["traditional_pattern"],
        image_ids=[1],
    )

    async def scenario() -> None:
        for _ in range(20):
            service = WorksService(InMemoryWorksStore(), limiter=limiter, clock=lambda: NOW)
            await service.create(_principal(), payload)
        blocked_store = InMemoryWorksStore()
        service = WorksService(blocked_store, limiter=limiter, clock=lambda: NOW)
        with pytest.raises(ApiError) as exc_info:
            await service.create(_principal(), payload)
        assert exc_info.value.status_code == 429 and exc_info.value.code == 42901
        assert exc_info.value.headers.get("Retry-After")
        assert blocked_store.works == {}

        # 校验失败不计入配额
        other_limiter = InMemoryRateLimiter(clock=lambda: 1000.0)
        bad_service = WorksService(InMemoryWorksStore(), limiter=other_limiter, clock=lambda: NOW)
        with pytest.raises(ApiError):
            await bad_service.create(_principal(), payload.model_copy(update={"image_ids": [999]}))
        assert (await other_limiter.peek("works:create:1", 20, 3600)).remaining == 20

    asyncio.run(scenario())


class _FakeLLM:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    async def chat_text(self, messages, **kwargs):
        if self.fail:
            raise RuntimeError("gateway down")
        return LLMResult(
            content="{}",
            model="glm-4-flash-250414",
            finish_reason="stop",
            usage={"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            provider="zhipu-free",
            estimated_cost=0.0,
            price_version="free-v1",
        )

    async def chat_vision(self, prompt, image_url, **kwargs):
        return await self.chat_text([])


def _handlers(llm, metrics) -> AgentToolHandlers:
    return AgentToolHandlers(
        works=None,
        market=None,
        knowledge=None,
        inference=None,
        llm=llm,
        agent_data=None,
        publish_data=None,
        publish=None,
        metrics=metrics,
    )


def test_agent_handlers_observe_llm_success_and_failure_metrics() -> None:
    metrics = MetricsRegistry()
    handlers = _handlers(_FakeLLM(), metrics)

    async def scenario() -> None:
        await handlers._chat_text([{"role": "user", "content": "你好"}], session_id=1, user_id=2)
        with pytest.raises(LLMUnavailable):
            await _handlers(_FakeLLM(fail=True), metrics)._chat_text(
                [{"role": "user", "content": "你好"}], session_id=1, user_id=2
            )

    asyncio.run(scenario())
    text = metrics.render()
    assert 'llm_calls_total{model="glm-4-flash-250414",provider="zhipu-free",result="success"} 1' in text
    assert 'llm_tokens_total{kind="total_tokens",model="glm-4-flash-250414",provider="zhipu-free"} 30' in text
    assert 'llm_cost_cny_total{model="glm-4-flash-250414",price_version="free-v1",provider="zhipu-free"} 0' in text
    assert 'llm_calls_total{model="unknown",provider="gateway",result="error"} 1' in text


def test_multi_provider_gateway_reports_provider_cost_and_price_version() -> None:
    providers = parse_provider_configs(
        json.dumps(
            [
                {
                    "name": "zhipu-paid",
                    "base_url": "https://paid.example/v1",
                    "api_key": "k",
                    "text_models": ["glm-4.7"],
                    "paid": True,
                    "input_per_million": "3",
                    "cached_input_per_million": "0.6",
                    "output_per_million": "14",
                    "price_version": "zhipu-2026-12",
                }
            ]
        )
    )

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            },
        )

    router = MultiProviderGateway(
        providers,
        max_attempts=1,
        transport=httpx.MockTransport(handler),
        sleep=lambda _: asyncio.sleep(0),
    )
    result = asyncio.run(router.chat_text([{"role": "user", "content": "你好"}]))
    assert result.provider == "zhipu-paid"
    assert result.price_version == "zhipu-2026-12"
    assert result.estimated_cost == pytest.approx((12 * 3 + 8 * 14) / 1_000_000)
    assert result.usage["total_tokens"] == 20
