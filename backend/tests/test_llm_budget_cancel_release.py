"""工具外层超时/任务取消场景下的大模型预算预占释放回归测试。"""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import pytest

from app.llm.budget import BudgetGuard, BudgetLimits, ModelPrice
from app.llm.gateway import LLMResult
from app.llm.router import BudgetContext, MultiProviderGateway, parse_provider_configs

PRICE = ModelPrice(
    model="qwen-plus",
    input_per_million=Decimal("2.4"),
    cached_input_per_million=Decimal("2.4"),
    output_per_million=Decimal("10"),
    version="bailian-price-v1",
)


def _router(budget, call) -> MultiProviderGateway:
    providers = parse_provider_configs(
        json.dumps(
            [
                {
                    "name": "bailian",
                    "base_url": "https://bailian.example/v1",
                    "api_key": "test-key",
                    "text_models": ["qwen-plus"],
                    "vl_models": ["qwen3-vl-plus"],
                    "input_per_million": "2.4",
                    "cached_input_per_million": "2.4",
                    "output_per_million": "10",
                    "price_version": "bailian-price-v1",
                }
            ]
        )
    )
    gateway = object.__new__(MultiProviderGateway)
    gateway._entries = [(providers[0], object())]
    gateway._budget = budget
    gateway._default_max_output_tokens = 100
    return gateway, call


def _guard() -> BudgetGuard:
    return BudgetGuard(
        limits=BudgetLimits(
            session_token_limit=20000,
            session_cost_limit=Decimal("0.50"),
            user_daily_token_limit=100000,
            user_daily_cost_limit=Decimal("10.00"),
            global_daily_cost_limit=Decimal("25.00"),
        ),
        price=PRICE,
    )


def test_wait_for_tool_timeout_releases_in_memory_reservation() -> None:
    async def scenario() -> None:
        guard = _guard()
        entered = asyncio.Event()

        async def slow_call(_gateway):
            entered.set()
            await asyncio.sleep(60)
            raise AssertionError("unreachable")

        gateway, _ = _router(guard, slow_call)
        task = asyncio.create_task(
            gateway._call(
                slow_call,
                budget_context=BudgetContext(session_id="s-timeout", user_id=1),
                input_tokens=100,
                max_tokens=100,
                image_count=0,
            )
        )
        await entered.wait()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(task, timeout=0.05)

        for tier, bucket in (
            ("session", "s-timeout"),
            ("user_daily", f"1:{guard._clock().date().isoformat()}"),
            ("global_daily", guard._clock().date().isoformat()),
        ):
            usage = await guard.usage(tier, bucket)
            assert usage.tokens == 0
            assert usage.cost == Decimal("0")
        assert guard._reservations == {}

    asyncio.run(scenario())


def test_task_cancellation_releases_redis_guard_without_masking_error() -> None:
    class _RecordingBudget:
        price = PRICE

        def __init__(self) -> None:
            self.released: list[str] = []

        async def reserve(self, request_id, **kwargs):
            return None

        async def release(self, request_id):
            self.released.append(request_id)

    async def scenario() -> None:
        budget = _RecordingBudget()
        entered = asyncio.Event()

        async def slow_call(_gateway):
            entered.set()
            await asyncio.sleep(60)

        gateway, _ = _router(budget, slow_call)
        task = asyncio.create_task(
            gateway._call(
                slow_call,
                budget_context=BudgetContext(session_id="s-cancel", user_id=1),
                input_tokens=100,
                max_tokens=100,
                image_count=0,
            )
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(budget.released) == 1

    asyncio.run(scenario())


def test_unexpected_settle_failure_releases_without_masking_original_exception() -> None:
    class _FailingSettleBudget:
        price = PRICE

        def __init__(self) -> None:
            self.released: list[str] = []

        async def reserve(self, request_id, **kwargs):
            return None

        async def settle(self, request_id, **kwargs):
            raise RuntimeError("redis settle unavailable")

        async def release(self, request_id):
            self.released.append(request_id)

    async def scenario() -> None:
        budget = _FailingSettleBudget()

        async def ok_call(_gateway):
            return LLMResult(
                content="ok",
                model="qwen-plus",
                finish_reason="stop",
                usage={"prompt_tokens": 10, "completion_tokens": 5},
            )

        gateway, _ = _router(budget, ok_call)
        with pytest.raises(RuntimeError, match="redis settle unavailable"):
            await gateway._call(
                ok_call,
                budget_context=BudgetContext(session_id="s-settle", user_id=1),
                input_tokens=10,
                max_tokens=10,
                image_count=0,
            )
        assert len(budget.released) == 1

    asyncio.run(scenario())
