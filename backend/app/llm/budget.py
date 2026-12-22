"""大模型三级预算熔断（P3-32，智能体方案设计 5.3）。

三级额度：单会话（默认 20,000 token 且估算成本 ≤ ¥0.05）、单用户自然日
（100,000 token 且 ≤ ¥1.00）、全局自然日（≤ ¥100.00）。调用前按最高可能费用
预占，调用后按供应商实际 usage 结算，发送前失败全额释放；达到 80% 产生预警，
超过 100% 直接抛不可重试的预算错误，不当作瞬时故障重试。

当前实现为进程内计数器（asyncio 锁保证同进程并发安全），Redis Lua 原子预占与
PostgreSQL 流水持久化在部署接入 P3-31/监控时替换存储实现；错误码与结算语义不变。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

MILLION = Decimal("1000000")
# 视觉单图 token 保守估算（仅用于调用前预占，结算以供应商 usage 为准）。
IMAGE_TOKENS_PER_IMAGE = 1000

SESSION_BUDGET_EXCEEDED = "SESSION_BUDGET_EXCEEDED"
USER_DAILY_BUDGET_EXCEEDED = "USER_DAILY_BUDGET_EXCEEDED"
GLOBAL_DAILY_BUDGET_EXCEEDED = "GLOBAL_DAILY_BUDGET_EXCEEDED"
BUDGET_WARNING = "BUDGET_WARNING"


class BudgetExceededError(Exception):
    """预算硬熔断：retryable 恒为 False，状态机不得重试。"""

    retryable = False

    def __init__(self, code: str, tier: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.tier = tier
        self.message = message


@dataclass(frozen=True)
class BudgetLimits:
    """三级额度配置（服务端配置，模型与用户消息不可修改）。"""

    session_token_limit: int = 20000
    session_cost_limit: Decimal = Decimal("0.05")
    user_daily_token_limit: int = 100000
    user_daily_cost_limit: Decimal = Decimal("1.00")
    global_daily_cost_limit: Decimal = Decimal("100.00")
    warning_ratio: Decimal = Decimal("0.8")


@dataclass(frozen=True)
class ModelPrice:
    """模型单价（人民币/百万 token），带价格配置版本便于对账。"""

    model: str
    input_per_million: Decimal
    cached_input_per_million: Decimal
    output_per_million: Decimal
    currency: str = "CNY"
    version: str = "price-v1"

    @classmethod
    def free(cls, model: str, *, version: str = "free-v1") -> ModelPrice:
        zero = Decimal("0")
        return cls(
            model=model,
            input_per_million=zero,
            cached_input_per_million=zero,
            output_per_million=zero,
            version=version,
        )

    def cost(
        self,
        *,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int = 0,
        image_tokens: int = 0,
    ) -> Decimal:
        """按“未命中输入 + 缓存命中 + 图像 + 输出”分项计费，四舍五入到 6 位小数。"""

        billable_input = max(input_tokens - cached_input_tokens, 0) + image_tokens
        total = (
            Decimal(billable_input) * self.input_per_million
            + Decimal(cached_input_tokens) * self.cached_input_per_million
            + Decimal(output_tokens) * self.output_per_million
        ) / MILLION
        return total.quantize(Decimal("0.000001"))


@dataclass
class Usage:
    """某一额度桶的累计用量。"""

    tokens: int = 0
    cost: Decimal = Decimal("0")


@dataclass(frozen=True)
class CostEstimate:
    """调用前保守估算与预占结果。"""

    request_id: str
    tokens: int
    cost: Decimal
    currency: str
    price_version: str
    input_tokens: int
    image_tokens: int
    max_output_tokens: int
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Settlement:
    """调用后实际结算结果。"""

    request_id: str
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    image_tokens: int
    tokens: int
    cost: Decimal
    currency: str
    price_version: str
    tripped: tuple[str, ...] = ()


@dataclass
class _Reservation:
    tokens: int
    cost: Decimal
    price: ModelPrice
    keys: tuple[tuple[str, str], ...] = field(default_factory=tuple)


_TIER_CODES = {
    "session": SESSION_BUDGET_EXCEEDED,
    "user_daily": USER_DAILY_BUDGET_EXCEEDED,
    "global_daily": GLOBAL_DAILY_BUDGET_EXCEEDED,
}


class BudgetGuard:
    """三级预算检查、预占、结算与释放。"""

    def __init__(
        self,
        *,
        limits: BudgetLimits | None = None,
        price: ModelPrice,
        timezone_name: str = "Asia/Shanghai",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._limits = limits or BudgetLimits()
        self._price = price
        self._tz = ZoneInfo(timezone_name)
        self._clock = clock or (lambda: datetime.now(self._tz))
        self._usage: dict[tuple[str, str], Usage] = {}
        self._reservations: dict[str, _Reservation] = {}
        self._warnings: list[str] = []
        self._lock = asyncio.Lock()

    @property
    def price(self) -> ModelPrice:
        return self._price

    @property
    def warnings(self) -> tuple[str, ...]:
        """最近一次预占/结算产生的预警（供日志与监控采集）。"""

        return tuple(self._warnings)

    def _today(self) -> str:
        return self._clock().astimezone(self._tz).date().isoformat()

    def _bucket_keys(self, session_id: str | None, user_id: int | str | None) -> list[tuple[str, str]]:
        today = self._today()
        keys: list[tuple[str, str]] = []
        if session_id is not None:
            keys.append(("session", str(session_id)))
        if user_id is not None:
            keys.append(("user_daily", f"{user_id}:{today}"))
        keys.append(("global_daily", today))
        return keys

    def _check(
        self,
        tier: str,
        usage: Usage,
        add_tokens: int,
        add_cost: Decimal,
    ) -> tuple[Usage, list[str]]:
        projected = Usage(tokens=usage.tokens + add_tokens, cost=usage.cost + add_cost)
        checks: list[tuple[int | None, Decimal, str]] = []
        if tier == "session":
            checks = [
                (self._limits.session_token_limit, self._limits.session_cost_limit, "单会话"),
            ]
        elif tier == "user_daily":
            checks = [
                (self._limits.user_daily_token_limit, self._limits.user_daily_cost_limit, "用户日"),
            ]
        else:
            checks = [(None, self._limits.global_daily_cost_limit, "全局日")]
        warnings: list[str] = []
        ratio = self._limits.warning_ratio
        for token_limit, cost_limit, label in checks:
            if token_limit is not None and projected.tokens > token_limit:
                raise BudgetExceededError(
                    _TIER_CODES[tier],
                    tier,
                    f"{label} token 额度已用尽（{projected.tokens}/{token_limit}）",
                )
            if projected.cost > cost_limit:
                raise BudgetExceededError(
                    _TIER_CODES[tier],
                    tier,
                    f"{label} 费用额度已用尽（{projected.cost}/{cost_limit}）",
                )
            if token_limit is not None and token_limit > 0:
                if Decimal(projected.tokens) >= Decimal(token_limit) * ratio:
                    warnings.append(f"{BUDGET_WARNING}:{tier}:tokens")
            if cost_limit > 0 and projected.cost >= cost_limit * ratio:
                warnings.append(f"{BUDGET_WARNING}:{tier}:cost")
        return projected, warnings

    async def reserve(
        self,
        request_id: str,
        *,
        session_id: str | None,
        user_id: int | str | None,
        input_tokens: int,
        max_output_tokens: int,
        image_count: int = 0,
        price: ModelPrice | None = None,
    ) -> CostEstimate:
        """调用前按最高可能费用预占三级额度；任一额度不足即熔断。"""

        if input_tokens < 0 or max_output_tokens < 0 or image_count < 0:
            raise ValueError("token 与图片数量不能为负数")
        active_price = price or self._price
        image_tokens = image_count * IMAGE_TOKENS_PER_IMAGE
        reserved_tokens = input_tokens + image_tokens + max_output_tokens
        reserved_cost = active_price.cost(
            input_tokens=input_tokens,
            output_tokens=max_output_tokens,
            image_tokens=image_tokens,
        )
        keys = self._bucket_keys(session_id, user_id)
        async with self._lock:
            if request_id in self._reservations:
                raise ValueError(f"重复的预算预占请求：{request_id}")
            projections: list[tuple[tuple[str, str], Usage]] = []
            warnings: list[str] = []
            for key in keys:
                usage = self._usage.get(key, Usage())
                projected, bucket_warnings = self._check(key[0], usage, reserved_tokens, reserved_cost)
                projections.append((key, projected))
                warnings.extend(bucket_warnings)
            for key, projected in projections:
                self._usage[key] = projected
            self._reservations[request_id] = _Reservation(
                tokens=reserved_tokens, cost=reserved_cost, price=active_price, keys=tuple(keys)
            )
            self._warnings = warnings
        return CostEstimate(
            request_id=request_id,
            tokens=reserved_tokens,
            cost=reserved_cost,
            currency=active_price.currency,
            price_version=active_price.version,
            input_tokens=input_tokens,
            image_tokens=image_tokens,
            max_output_tokens=max_output_tokens,
            warnings=tuple(warnings),
        )

    async def settle(
        self,
        request_id: str,
        *,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int = 0,
        image_tokens: int = 0,
    ) -> Settlement:
        """调用后按实际 usage 多退少补；实际超出预占时仍落账并返回触发的熔断级别。"""

        actual_tokens = input_tokens + image_tokens + output_tokens
        async with self._lock:
            reservation = self._reservations.pop(request_id, None)
            if reservation is None:
                raise ValueError(f"未找到预算预占：{request_id}")
            active_price = reservation.price
            actual_cost = active_price.cost(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_input_tokens,
                image_tokens=image_tokens,
            )
            delta_tokens = actual_tokens - reservation.tokens
            delta_cost = actual_cost - reservation.cost
            tripped: list[str] = []
            for key in reservation.keys:
                usage = self._usage.get(key, Usage())
                usage.tokens = max(usage.tokens + delta_tokens, 0)
                usage.cost = max(usage.cost + delta_cost, Decimal("0"))
                self._usage[key] = usage
                try:
                    _, _ = self._check(key[0], Usage(), usage.tokens, usage.cost)
                except BudgetExceededError as exc:
                    tripped.append(exc.code)
        return Settlement(
            request_id=request_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            image_tokens=image_tokens,
            tokens=actual_tokens,
            cost=actual_cost,
            currency=active_price.currency,
            price_version=active_price.version,
            tripped=tuple(tripped),
        )

    async def release(self, request_id: str) -> None:
        """请求发送前失败时全额释放预占。"""

        async with self._lock:
            reservation = self._reservations.pop(request_id, None)
            if reservation is None:
                return
            for key in reservation.keys:
                usage = self._usage.get(key, Usage())
                usage.tokens = max(usage.tokens - reservation.tokens, 0)
                usage.cost = max(usage.cost - reservation.cost, Decimal("0"))
                self._usage[key] = usage

    async def usage(self, tier: str, bucket: str) -> Usage:
        """读取某一额度桶当前用量（测试与监控使用）。"""

        async with self._lock:
            usage = self._usage.get((tier, bucket))
            return Usage(tokens=usage.tokens, cost=usage.cost) if usage else Usage()
