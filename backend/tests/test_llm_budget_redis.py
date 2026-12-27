"""Redis 跨进程三级预算守卫测试：Lua 调用参数、失败关闭、结算与降级口径。"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.llm.budget import (
    BUDGET_BACKEND_UNAVAILABLE,
    BudgetExceededError,
    BudgetGuard,
    BudgetLimits,
    ModelPrice,
    RedisBudgetGuard,
)
from app.llm.router import BudgetContext, MultiProviderGateway, build_gateway_from_settings_v2, parse_provider_configs

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))


def _price(**overrides) -> ModelPrice:
    payload = {
        "model": "qwen-plus",
        "input_per_million": Decimal("2.4"),
        "cached_input_per_million": Decimal("2.4"),
        "output_per_million": Decimal("10"),
        "version": "bailian-price-v1",
    }
    payload.update(overrides)
    return ModelPrice(**payload)


class _FakeRedis:
    def __init__(self, *, responses=None, error: Exception | None = None, hmget_values=None) -> None:
        self.responses = list(responses or [])
        self.error = error
        self.hmget_values = hmget_values
        self.eval_calls: list[tuple[str, int, tuple]] = []
        self.hmget_calls: list[tuple] = []

    async def eval(self, script, numkeys, *args):
        self.eval_calls.append((script, numkeys, args))
        if self.error is not None:
            raise self.error
        return self.responses.pop(0)

    async def hmget(self, key, *fields):
        self.hmget_calls.append((key, fields))
        return self.hmget_values


def _guard(client: _FakeRedis, **overrides) -> RedisBudgetGuard:
    limits = overrides.pop(
        "limits",
        BudgetLimits(
            session_token_limit=20000,
            session_cost_limit=Decimal("0.50"),
            user_daily_token_limit=100000,
            user_daily_cost_limit=Decimal("10.00"),
            global_daily_cost_limit=Decimal("25.00"),
        ),
    )
    return RedisBudgetGuard(limits=limits, price=_price(), client=client, clock=lambda: NOW, **overrides)


def test_redis_reserve_writes_shared_buckets_and_returns_warnings() -> None:
    client = _FakeRedis(responses=[["ok", "BUDGET_WARNING:session:cost"]])
    guard = _guard(client)

    estimate = asyncio.run(
        guard.reserve(
            "req-1",
            session_id="s-9",
            user_id=7,
            input_tokens=3000,
            max_output_tokens=1000,
        )
    )

    assert estimate.tokens == 4000
    expected_cost = (Decimal("3000") * Decimal("2.4") + Decimal("1000") * Decimal("10")) / Decimal("1000000")
    assert estimate.cost == expected_cost
    assert estimate.price_version == "bailian-price-v1"
    assert estimate.warnings == ("BUDGET_WARNING:session:cost",)
    assert guard.warnings == ("BUDGET_WARNING:session:cost",)

    _, numkeys, args = client.eval_calls[0]
    assert numkeys == 1
    assert args[0] == "hl:llm_budget:res:req-1"
    assert args[1] == 4000
    assert args[2] == int(expected_cost * Decimal("1000000"))
    assert args[3] == 80
    assert args[4] == 3
    bucket_args = list(args[6:])
    assert bucket_args[0:2] == ["session", "hl:llm_budget:usage:session:s-9"]
    assert bucket_args[6:8] == ["user_daily", "hl:llm_budget:usage:user_daily:7:2026-12-27"]
    assert bucket_args[12:14] == ["global_daily", "hl:llm_budget:usage:global_daily:2026-12-27"]
    assert bucket_args[14] == 2 * 86400
    assert bucket_args[15] == -1  # 全局日只检查费用，不设置 token 上限
    assert bucket_args[16] == 25_000_000


def test_redis_reserve_raises_budget_error_and_duplicate_value_error() -> None:
    client = _FakeRedis(
        responses=[
            [
                "err",
                "budget",
                "USER_DAILY_BUDGET_EXCEEDED",
                "user_daily",
                "hl:llm_budget:usage:user_daily:7:2026-12-27",
                "cost",
                "10500000",
                "10000000",
            ],
            ["err", "duplicate"],
        ]
    )
    guard = _guard(client)

    with pytest.raises(BudgetExceededError) as exc_info:
        asyncio.run(guard.reserve("req-2", session_id="s-1", user_id=7, input_tokens=10, max_output_tokens=10))
    assert exc_info.value.code == "USER_DAILY_BUDGET_EXCEEDED"
    assert exc_info.value.tier == "user_daily"
    assert "用户日 费用额度已用尽" in str(exc_info.value)
    assert "10.5" in str(exc_info.value)

    with pytest.raises(ValueError, match="重复"):
        asyncio.run(guard.reserve("req-2", session_id="s-1", user_id=7, input_tokens=10, max_output_tokens=10))


def test_redis_unavailable_fails_closed_before_http(caplog) -> None:
    client = _FakeRedis(error=ConnectionError("redis down"))
    guard = _guard(client)
    providers = parse_provider_configs(
        json.dumps(
            [
                {
                    "name": "bailian",
                    "base_url": "https://bailian.example/v1",
                    "api_key": "k",
                    "text_models": ["qwen-plus"],
                    "paid": True,
                    "input_per_million": "2.4",
                    "output_per_million": "10",
                    "price_version": "bailian-price-v1",
                }
            ]
        )
    )
    http_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        http_calls.append(str(request.url))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    router = MultiProviderGateway(providers, budget=guard, transport=httpx.MockTransport(handler))
    with caplog.at_level("ERROR"):
        with pytest.raises(BudgetExceededError) as exc_info:
            asyncio.run(
                router.chat_text(
                    [{"role": "user", "content": "你好"}],
                    budget_context=BudgetContext(session_id="s-1", user_id=7),
                )
            )
    assert exc_info.value.code == BUDGET_BACKEND_UNAVAILABLE
    assert exc_info.value.tier == "backend"
    assert exc_info.value.retryable is False
    assert http_calls == []
    assert any(record.message == "llm_budget_backend_unavailable" for record in caplog.records)


def test_redis_settle_updates_actual_cost_and_reports_tripped() -> None:
    client = _FakeRedis(responses=[["ok", "SESSION_BUDGET_EXCEEDED"]])
    guard = _guard(client)

    settlement = asyncio.run(
        guard.settle(
            "req-3",
            input_tokens=1000,
            output_tokens=200,
            cached_input_tokens=100,
            image_tokens=0,
            cost=Decimal("0.003"),
        )
    )

    assert settlement.tokens == 1200
    assert settlement.cost == Decimal("0.003000")
    assert settlement.tripped == ("SESSION_BUDGET_EXCEEDED",)
    _, _, args = client.eval_calls[0]
    assert args[0] == "hl:llm_budget:res:req-3"
    assert args[1:5] == (1000, 200, 0, 3000)


def test_redis_settle_missing_and_backend_failure() -> None:
    missing = _FakeRedis(responses=[["err", "missing"]])
    with pytest.raises(ValueError, match="未找到预算预占"):
        asyncio.run(_guard(missing).settle("r", input_tokens=1, output_tokens=1))

    broken = _FakeRedis(error=TimeoutError("timeout"))
    with pytest.raises(BudgetExceededError) as exc_info:
        asyncio.run(_guard(broken).settle("r", input_tokens=1, output_tokens=1))
    assert exc_info.value.code == BUDGET_BACKEND_UNAVAILABLE


def test_redis_release_and_usage(caplog) -> None:
    client = _FakeRedis(responses=[1], hmget_values=["160", "375"])
    guard = _guard(client)

    asyncio.run(guard.release("req-4"))
    assert client.eval_calls[0][2][0] == "hl:llm_budget:res:req-4"

    usage = asyncio.run(guard.usage("session", "s-1"))
    assert usage.tokens == 160
    assert usage.cost == Decimal("0.000375")
    assert client.hmget_calls[0][0] == "hl:llm_budget:usage:session:s-1"

    failing = _FakeRedis(error=ConnectionError("down"))
    with caplog.at_level("ERROR"):
        asyncio.run(_guard(failing).release("req-5"))
    assert any(record.message == "llm_budget_release_failed" for record in caplog.records)


def test_memory_settle_accepts_actual_provider_cost() -> None:
    guard = BudgetGuard(
        limits=BudgetLimits(session_token_limit=20000, session_cost_limit=Decimal("1")),
        price=_price(),
    )

    async def scenario() -> None:
        await guard.reserve("r1", session_id="s1", user_id=7, input_tokens=10, max_output_tokens=10)
        settlement = await guard.settle("r1", input_tokens=10, output_tokens=5, cost=Decimal("0.0007"))
        assert settlement.cost == Decimal("0.000700")
        usage = await guard.usage("session", "s1")
        assert usage.cost == Decimal("0.000700")

    asyncio.run(scenario())


def test_router_settles_with_fallback_provider_actual_cost() -> None:
    providers = parse_provider_configs(
        json.dumps(
            [
                {
                    "name": "paid",
                    "base_url": "https://paid.example/v1",
                    "api_key": "k1",
                    "text_models": ["qwen-plus"],
                    "paid": True,
                    "input_per_million": "2.4",
                    "output_per_million": "10",
                    "price_version": "bailian-price-v1",
                },
                {
                    "name": "free",
                    "base_url": "https://free.example/v1",
                    "api_key": "k2",
                    "text_models": ["qwen-flash"],
                    "input_per_million": "0",
                    "output_per_million": "0",
                    "price_version": "free-v1",
                },
            ]
        )
    )

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if payload["model"] == "qwen-plus":
            return httpx.Response(401, json={"error": {"message": "no quota"}})
        return httpx.Response(
            200,
            json={
                "model": "qwen-flash",
                "choices": [{"message": {"role": "assistant", "content": "兜底"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            },
        )

    async def no_sleep(_: float) -> None:
        return None

    client = _FakeRedis(responses=[["ok"], ["ok"]])
    guard = _guard(client)
    router = MultiProviderGateway(
        providers, budget=guard, max_attempts=1, transport=httpx.MockTransport(handler), sleep=no_sleep
    )
    result = asyncio.run(
        router.chat_text(
            [{"role": "user", "content": "你好"}],
            budget_context=BudgetContext(session_id="s-1", user_id=7),
            input_tokens=20,
        )
    )

    assert result.provider == "free"
    assert result.estimated_cost == 0.0
    settle_args = client.eval_calls[1][2]
    assert settle_args[0].startswith("hl:llm_budget:res:")
    assert settle_args[1:5] == (12, 8, 0, 0)


def test_builder_uses_redis_guard_when_redis_url_configured() -> None:
    settings = SimpleNamespace(
        llm_providers_json=json.dumps(
            [
                {
                    "name": "bailian",
                    "base_url": "https://bailian.example/v1",
                    "api_key": "k",
                    "text_models": ["qwen-plus"],
                    "paid": True,
                    "input_per_million": "2.4",
                    "output_per_million": "10",
                    "price_version": "bailian-price-v1",
                }
            ]
        ),
        llm_budget_enabled=True,
        llm_session_token_limit=150000,
        llm_session_cost_limit="0.50",
        llm_user_daily_token_limit=1000000,
        llm_user_daily_cost_limit="10.0",
        llm_global_daily_cost_limit="25.0",
        redis_url="redis://:secret@redis:6379/0",
        app_timezone="Asia/Shanghai",
    )
    gateway = build_gateway_from_settings_v2(settings)
    assert isinstance(gateway._budget, RedisBudgetGuard)
    assert gateway._budget.price.version == "bailian-price-v1"
    assert gateway._budget._limits.session_cost_limit == Decimal("0.50")
    assert gateway._budget._limits.global_daily_cost_limit == Decimal("25.0")
