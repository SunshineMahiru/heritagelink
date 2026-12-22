"""P3-32 多供应商路由与三级预算熔断测试。"""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app.llm import (
    BudgetContext,
    BudgetExceededError,
    BudgetGuard,
    BudgetLimits,
    LLMGatewayError,
    ModelPrice,
    MultiProviderGateway,
    parse_provider_configs,
)


def _ok(content: str = "ok", model: str = "m", usage: dict | None = None) -> httpx.Response:
    body = {
        "id": "req-1",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    return httpx.Response(200, json=body)


def _err(status: int, code: str | None = None) -> httpx.Response:
    error = {"message": "boom"}
    if code:
        error["code"] = code
    return httpx.Response(status, json={"error": error})


def _run(coro):
    return asyncio.run(coro)


def _providers():
    return parse_provider_configs(
        json.dumps(
            [
                {
                    "name": "zhipu-paid",
                    "base_url": "https://paid.example/v1",
                    "api_key": "k1",
                    "text_models": ["glm-4.7"],
                    "vl_models": ["glm-4.6v"],
                    "paid": True,
                    "input_per_million": "3",
                    "cached_input_per_million": "0.6",
                    "output_per_million": "14",
                    "price_version": "zhipu-2026-12",
                },
                {
                    "name": "zhipu-free",
                    "base_url": "https://free.example/v1",
                    "api_key": "k2",
                    "text_models": ["glm-4-flash-250414", "glm-4.7-flash"],
                    "vl_models": ["glm-4v-flash", "glm-4.6v-flash"],
                },
            ]
        )
    )


def test_parse_provider_configs_and_legacy_fallback() -> None:
    providers = _providers()
    assert [provider.name for provider in providers] == ["zhipu-paid", "zhipu-free"]
    assert providers[0].paid is True and providers[0].text_models == ("glm-4.7",)
    assert str(providers[0].input_per_million) == "3"

    legacy = SimpleNamespace(
        llm_base_url="https://llm.example/v1",
        llm_api_key="k",
        llm_text_model="glm-4-flash-250414",
        llm_text_fallback="glm-4.7-flash",
        llm_vl_model="glm-4v-flash",
        llm_vl_fallback="glm-4.6v-flash",
        llm_thinking_disabled=True,
    )
    fallback = parse_provider_configs(None, legacy)
    assert len(fallback) == 1
    assert fallback[0].name == "default"
    assert fallback[0].text_models == ("glm-4-flash-250414", "glm-4.7-flash")

    with pytest.raises(LLMGatewayError):
        parse_provider_configs("{not json")
    assert parse_provider_configs("[]") == []


def test_router_falls_back_to_next_provider_on_unavailable() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload["model"])
        if payload["model"] == "glm-4.7":
            return _err(401)
        return _ok("兜底成功", model=payload["model"])

    async def no_sleep(_: float) -> None:
        return None

    router = MultiProviderGateway(_providers(), max_attempts=1, transport=httpx.MockTransport(handler), sleep=no_sleep)
    result = _run(router.chat_text([{"role": "user", "content": "你好"}]))

    assert result.content == "兜底成功"
    assert result.provider == "zhipu-free"
    assert seen == ["glm-4.7", "glm-4-flash-250414"]


def test_router_does_not_fallback_on_bad_request() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload["model"])
        return _err(400)

    router = MultiProviderGateway(_providers(), max_attempts=1, transport=httpx.MockTransport(handler), sleep=_no_sleep)
    with pytest.raises(LLMGatewayError) as exc_info:
        _run(router.chat_text([{"role": "user", "content": "坏请求"}]))

    assert exc_info.value.last_status == 400
    assert seen == ["glm-4.7"]


async def _no_sleep(_: float) -> None:
    return None


def test_budget_reserve_warning_settle_and_exhaustion() -> None:
    price = ModelPrice(
        model="glm-4.7",
        input_per_million=Decimal("3"),
        cached_input_per_million=Decimal("0.6"),
        output_per_million=Decimal("14"),
        version="zhipu-2026-12",
    )
    guard = BudgetGuard(limits=BudgetLimits(session_token_limit=1000, session_cost_limit=Decimal("1")), price=price)

    async def scenario() -> None:
        estimate = await guard.reserve("r1", session_id="s1", user_id=7, input_tokens=800, max_output_tokens=200)
        assert estimate.tokens == 1000
        assert "BUDGET_WARNING:session:tokens" in estimate.warnings
        settlement = await guard.settle("r1", input_tokens=500, output_tokens=100, cached_input_tokens=50)
        assert settlement.tokens == 600
        expected_cost = (
            Decimal(450) * Decimal("3") + Decimal("50") * Decimal("0.6") + Decimal("100") * Decimal("14")
        ) / Decimal("1000000")
        assert settlement.cost == expected_cost
        usage = await guard.usage("session", "s1")
        assert usage.tokens == 600

        with pytest.raises(BudgetExceededError) as exc_info:
            await guard.reserve("r2", session_id="s1", user_id=7, input_tokens=500, max_output_tokens=0)
        assert exc_info.value.code == "SESSION_BUDGET_EXCEEDED"
        assert exc_info.value.retryable is False

        # 发送前失败全额释放，不占用额度
        await guard.reserve("r3", session_id="s2", user_id=7, input_tokens=100, max_output_tokens=50)
        await guard.release("r3")
        assert (await guard.usage("session", "s2")).tokens == 0

    _run(scenario())


def test_budget_global_cost_and_user_daily_limits() -> None:
    price = ModelPrice(
        model="paid",
        input_per_million=Decimal("1000000"),
        cached_input_per_million=Decimal("0"),
        output_per_million=Decimal("0"),
    )
    guard = BudgetGuard(
        limits=BudgetLimits(
            session_token_limit=10**9,
            session_cost_limit=Decimal("1000"),
            user_daily_token_limit=3,
            user_daily_cost_limit=Decimal("100"),
            global_daily_cost_limit=Decimal("1.5"),
        ),
        price=price,
    )

    async def scenario() -> None:
        await guard.reserve("u1", session_id=None, user_id=1, input_tokens=1, max_output_tokens=0)
        await guard.settle("u1", input_tokens=1, output_tokens=0)
        with pytest.raises(BudgetExceededError) as exc_info:
            await guard.reserve("u2", session_id=None, user_id=1, input_tokens=3, max_output_tokens=0)
        assert exc_info.value.code == "USER_DAILY_BUDGET_EXCEEDED"
        # 另一用户仍可预占，但全局日预算 1.5 只剩 0.5
        await guard.reserve("u3", session_id=None, user_id=2, input_tokens=0, max_output_tokens=0)
        await guard.settle("u3", input_tokens=0, output_tokens=0)
        with pytest.raises(BudgetExceededError) as exc_info:
            await guard.reserve("g1", session_id=None, user_id=3, input_tokens=2, max_output_tokens=0)
        assert exc_info.value.code == "GLOBAL_DAILY_BUDGET_EXCEEDED"

    _run(scenario())


def test_router_budget_blocks_before_http_and_settles_actual_usage() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload["model"])
        return _ok("回答", model=payload["model"], usage={"prompt_tokens": 12, "completion_tokens": 8})

    price = ModelPrice(
        model="glm-4.7",
        input_per_million=Decimal("3"),
        cached_input_per_million=Decimal("0.6"),
        output_per_million=Decimal("14"),
        version="zhipu-2026-12",
    )
    guard = BudgetGuard(limits=BudgetLimits(session_token_limit=50, session_cost_limit=Decimal("10")), price=price)
    router = MultiProviderGateway(
        _providers(), budget=guard, max_attempts=1, transport=httpx.MockTransport(handler), sleep=_no_sleep
    )

    async def scenario() -> None:
        result = await router.chat_text(
            [{"role": "user", "content": "介绍"}],
            max_tokens=10,
            budget_context=BudgetContext(session_id="sess-1", user_id=9),
            input_tokens=20,
        )
        assert result.provider == "zhipu-paid"
        usage = await guard.usage("session", "sess-1")
        assert usage.tokens == 20  # prompt 12 + completion 8
        assert usage.cost == (Decimal("12") * Decimal("3") + Decimal("8") * Decimal("14")) / Decimal("1000000")

        with pytest.raises(BudgetExceededError) as exc_info:
            await router.chat_text(
                [{"role": "user", "content": "继续"}],
                max_tokens=100,
                budget_context=BudgetContext(session_id="sess-1", user_id=9),
                input_tokens=20,
            )
        assert exc_info.value.code == "SESSION_BUDGET_EXCEEDED"
        assert calls == ["glm-4.7"]

    _run(scenario())
