"""真实 Redis 下的共享预算守卫集成测试（默认标记 integration，不在单元测试基线中执行）。"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest

from app.llm.budget import BudgetExceededError, BudgetLimits, ModelPrice, RedisBudgetGuard

pytestmark = pytest.mark.integration


def _guard(redis_url: str, key_prefix: str) -> RedisBudgetGuard:
    return RedisBudgetGuard(
        limits=BudgetLimits(
            session_token_limit=100,
            session_cost_limit=Decimal("0.05"),
            user_daily_token_limit=1000,
            user_daily_cost_limit=Decimal("1.00"),
            global_daily_cost_limit=Decimal("10.00"),
        ),
        price=ModelPrice(
            model="qwen-plus",
            input_per_million=Decimal("2.4"),
            cached_input_per_million=Decimal("2.4"),
            output_per_million=Decimal("10"),
            version="bailian-price-test-v1",
        ),
        redis_url=redis_url,
        key_prefix=key_prefix,
    )


def test_redis_budget_guard_shared_across_guard_instances(clean_redis) -> None:
    prefix = f"hl:test:{uuid.uuid4().hex[:8]}"
    worker_guard = _guard(clean_redis, prefix)
    backend_guard = _guard(clean_redis, prefix)

    async def scenario() -> None:
        estimate = await worker_guard.reserve(
            "req-a", session_id="s-1", user_id=7, input_tokens=60, max_output_tokens=20
        )
        assert estimate.tokens == 80
        assert "BUDGET_WARNING:session:tokens" in estimate.warnings

        settlement = await worker_guard.settle("req-a", input_tokens=60, output_tokens=20, cost=Decimal("0.012300"))
        assert settlement.tokens == 80
        assert settlement.cost == Decimal("0.012300")

        usage = await backend_guard.usage("session", "s-1")
        assert usage.tokens == 80
        assert usage.cost == Decimal("0.012300")

        with pytest.raises(BudgetExceededError) as exc_info:
            await backend_guard.reserve("req-b", session_id="s-1", user_id=7, input_tokens=20, max_output_tokens=1)
        assert exc_info.value.code == "SESSION_BUDGET_EXCEEDED"

        await backend_guard.reserve("req-c", session_id="s-2", user_id=7, input_tokens=50, max_output_tokens=0)
        assert (await worker_guard.usage("session", "s-2")).tokens == 50
        await worker_guard.release("req-c")
        assert (await backend_guard.usage("session", "s-2")).tokens == 0

        # 重复预占请求 ID 必须被拒绝
        await backend_guard.reserve("req-d", session_id="s-3", user_id=7, input_tokens=1, max_output_tokens=0)
        with pytest.raises(ValueError):
            await worker_guard.reserve("req-d", session_id="s-3", user_id=7, input_tokens=1, max_output_tokens=0)
        await worker_guard.release("req-d")

    asyncio.run(scenario())
