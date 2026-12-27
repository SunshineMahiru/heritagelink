"""大模型三级预算熔断（P3-32，智能体方案设计 5.3）。

三级额度：单会话（默认 20,000 token 且估算成本 ≤ ¥0.05）、单用户自然日
（100,000 token 且 ≤ ¥1.00）、全局自然日（≤ ¥100.00）。调用前按最高可能费用
预占，调用后按供应商实际 usage 结算，发送前失败全额释放；达到 80% 产生预警，
超过 100% 直接抛不可重试的预算错误，不当作瞬时故障重试。

当前提供两套实现：

- ``BudgetGuard``：进程内计数器（asyncio 锁保证同进程并发安全），用于单元测试与未配置 Redis 的开发环境；
- ``RedisBudgetGuard``：基于 Redis Lua 脚本的跨进程原子预占/结算/释放，生产环境（Worker 与
  backend 分属不同进程）共享会话、用户自然日与全局自然日三级额度；Redis 不可用时按设计
  失败关闭（拒绝新的收费调用并记录错误），不静默超支。

两套实现保持相同的错误码、预占/结算/释放语义与告警口径。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol
from zoneinfo import ZoneInfo

MILLION = Decimal("1000000")
MICRO = Decimal("1000000")
_COST_QUANT = Decimal("0.000001")
# 视觉单图 token 保守估算（仅用于调用前预占，结算以供应商 usage 为准）。
IMAGE_TOKENS_PER_IMAGE = 1000

SESSION_BUDGET_EXCEEDED = "SESSION_BUDGET_EXCEEDED"
USER_DAILY_BUDGET_EXCEEDED = "USER_DAILY_BUDGET_EXCEEDED"
GLOBAL_DAILY_BUDGET_EXCEEDED = "GLOBAL_DAILY_BUDGET_EXCEEDED"
BUDGET_BACKEND_UNAVAILABLE = "BUDGET_BACKEND_UNAVAILABLE"
BUDGET_WARNING = "BUDGET_WARNING"

_TIER_LABELS = {
    "session": "单会话",
    "user_daily": "用户日",
    "global_daily": "全局日",
}
_TIER_CODES = {
    "session": SESSION_BUDGET_EXCEEDED,
    "user_daily": USER_DAILY_BUDGET_EXCEEDED,
    "global_daily": GLOBAL_DAILY_BUDGET_EXCEEDED,
}
_LOGGER = logging.getLogger("heritagelink.llm.budget")


def _to_micro(value: Decimal) -> int:
    """人民币元转整数微元（1e-6 元），避免 Lua 浮点累计误差。"""

    return int((value * MICRO).quantize(Decimal("1")))


def _from_micro(value: int | str) -> Decimal:
    return (Decimal(str(value)) / MICRO).quantize(_COST_QUANT)


def _format_cost(micro: int | str) -> str:
    return format(_from_micro(micro).normalize(), "f")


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


class BudgetPort(Protocol):
    """网关依赖的预算守卫接口（内存与 Redis 实现共用）。"""

    @property
    def price(self) -> ModelPrice: ...

    @property
    def warnings(self) -> tuple[str, ...]: ...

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
    ) -> CostEstimate: ...

    async def settle(
        self,
        request_id: str,
        *,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int = 0,
        image_tokens: int = 0,
        cost: Decimal | None = None,
    ) -> Settlement: ...

    async def release(self, request_id: str) -> None: ...

    async def usage(self, tier: str, bucket: str) -> Usage: ...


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
        cost: Decimal | None = None,
    ) -> Settlement:
        """调用后按实际 usage 多退少补；实际超出预占时仍落账并返回触发的熔断级别。

        ``cost`` 由网关按实际命中的供应商单价计算传入（主备供应商单价不同）；缺省时按预占单价计算。
        """

        actual_tokens = input_tokens + image_tokens + output_tokens
        async with self._lock:
            reservation = self._reservations.pop(request_id, None)
            if reservation is None:
                raise ValueError(f"未找到预算预占：{request_id}")
            active_price = reservation.price
            if cost is not None:
                actual_cost = max(Decimal(cost), Decimal("0")).quantize(_COST_QUANT)
            else:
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


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


class RedisBudgetGuard:
    """Redis Lua 原子三级预算守卫（Worker 与 backend 跨进程共享）。

    - 用法桶以 ``hl:llm_budget:usage:{tier}:{bucket}`` 存 ``tokens`` 与 ``cost``（整数微元），
      日桶键包含 Asia/Shanghai 自然日并设置过期时间；
    - 预占记录以 ``hl:llm_budget:res:{request_id}`` 保存预占额度与桶快照，带 TTL 防止进程崩溃泄漏；
    - Redis 不可用或脚本执行失败时**失败关闭**：拒绝新的收费调用并记录错误日志，不退回进程内计数造成超支。
    """

    RESERVE_SCRIPT = """
local res_key = KEYS[1]
if redis.call('EXISTS', res_key) == 1 then
  return {'err', 'duplicate'}
end
local reserved_tokens = tonumber(ARGV[1])
local reserved_cost = tonumber(ARGV[2])
local warning_percent = tonumber(ARGV[3])
local count = tonumber(ARGV[4])
local res_ttl = tonumber(ARGV[5])
local payload = {t = reserved_tokens, c = reserved_cost, buckets = {}}
local projected = {}
local idx = 6
for i = 1, count do
  local tier = ARGV[idx]
  local key = ARGV[idx + 1]
  local ttl = tonumber(ARGV[idx + 2])
  local token_limit = tonumber(ARGV[idx + 3])
  local cost_limit = tonumber(ARGV[idx + 4])
  local code = ARGV[idx + 5]
  idx = idx + 6
  local cur_t = tonumber(redis.call('HGET', key, 'tokens') or '0') or 0
  local cur_c = tonumber(redis.call('HGET', key, 'cost') or '0') or 0
  local new_t = cur_t + reserved_tokens
  local new_c = cur_c + reserved_cost
  if token_limit >= 0 and new_t > token_limit then
    return {'err', 'budget', code, tier, key, 'token', tostring(new_t), tostring(token_limit)}
  end
  if cost_limit >= 0 and new_c > cost_limit then
    return {'err', 'budget', code, tier, key, 'cost', tostring(new_c), tostring(cost_limit)}
  end
  projected[#projected + 1] = {
    tier = tier, key = key, t = new_t, c = new_c, tl = token_limit, cl = cost_limit, ttl = ttl, code = code
  }
  payload.buckets[#payload.buckets + 1] = {
    tier = tier, key = key, ttl = ttl, tl = token_limit, cl = cost_limit, code = code
  }
end
local warnings = {}
for i = 1, #projected do
  local p = projected[i]
  if p.tl > 0 and p.t * 100 >= p.tl * warning_percent then
    warnings[#warnings + 1] = 'BUDGET_WARNING:' .. p.tier .. ':tokens'
  end
  if p.cl > 0 and p.c * 100 >= p.cl * warning_percent then
    warnings[#warnings + 1] = 'BUDGET_WARNING:' .. p.tier .. ':cost'
  end
end
for i = 1, #projected do
  local p = projected[i]
  redis.call('HINCRBY', p.key, 'tokens', reserved_tokens)
  redis.call('HINCRBY', p.key, 'cost', reserved_cost)
  if redis.call('TTL', p.key) < 0 then
    redis.call('EXPIRE', p.key, p.ttl)
  end
end
redis.call('SET', res_key, cjson.encode(payload), 'EX', res_ttl)
local out = {'ok'}
for i = 1, #warnings do
  out[#out + 1] = warnings[i]
end
return out
"""

    SETTLE_SCRIPT = """
local raw = redis.call('GET', KEYS[1])
if not raw then
  return {'err', 'missing'}
end
local res = cjson.decode(raw)
local input_tokens = tonumber(ARGV[1])
local output_tokens = tonumber(ARGV[2])
local image_tokens = tonumber(ARGV[3])
local actual_cost = tonumber(ARGV[4])
local actual_tokens = input_tokens + output_tokens + image_tokens
local delta_tokens = actual_tokens - res.t
local delta_cost = actual_cost - res.c
local tripped = {}
for i = 1, #res.buckets do
  local b = res.buckets[i]
  local cur_t = tonumber(redis.call('HGET', b.key, 'tokens') or '0') or 0
  local cur_c = tonumber(redis.call('HGET', b.key, 'cost') or '0') or 0
  local new_t = cur_t + delta_tokens
  if new_t < 0 then new_t = 0 end
  local new_c = cur_c + delta_cost
  if new_c < 0 then new_c = 0 end
  redis.call('HSET', b.key, 'tokens', new_t, 'cost', new_c)
  if redis.call('TTL', b.key) < 0 then
    redis.call('EXPIRE', b.key, b.ttl)
  end
  local exceeded = false
  if b.tl >= 0 and new_t > b.tl then exceeded = true end
  if b.cl >= 0 and new_c > b.cl then exceeded = true end
  if exceeded then
    tripped[#tripped + 1] = b.code
  end
end
redis.call('DEL', KEYS[1])
local out = {'ok'}
for i = 1, #tripped do
  out[#out + 1] = tripped[i]
end
return out
"""

    RELEASE_SCRIPT = """
local raw = redis.call('GET', KEYS[1])
if not raw then return 0 end
local res = cjson.decode(raw)
for i = 1, #res.buckets do
  local b = res.buckets[i]
  local cur_t = tonumber(redis.call('HGET', b.key, 'tokens') or '0') or 0
  local cur_c = tonumber(redis.call('HGET', b.key, 'cost') or '0') or 0
  local new_t = cur_t - res.t
  if new_t < 0 then new_t = 0 end
  local new_c = cur_c - res.c
  if new_c < 0 then new_c = 0 end
  redis.call('HSET', b.key, 'tokens', new_t, 'cost', new_c)
  if redis.call('TTL', b.key) < 0 then
    redis.call('EXPIRE', b.key, b.ttl)
  end
end
redis.call('DEL', KEYS[1])
return 1
"""

    KEY_PREFIX = "hl:llm_budget"

    def __init__(
        self,
        *,
        limits: BudgetLimits | None = None,
        price: ModelPrice,
        redis_url: str | None = None,
        client: Any | None = None,
        timezone_name: str = "Asia/Shanghai",
        clock: Callable[[], datetime] | None = None,
        key_prefix: str = KEY_PREFIX,
        reservation_ttl_seconds: int = 1800,
        session_ttl_seconds: int = 7 * 86400,
        daily_ttl_seconds: int = 2 * 86400,
        logger: logging.Logger | None = None,
    ) -> None:
        if client is None and not redis_url:
            raise ValueError("RedisBudgetGuard 需要 redis_url 或注入 client")
        self._limits = limits or BudgetLimits()
        self._price = price
        self._redis_url = redis_url
        self._client = client
        self._tz = ZoneInfo(timezone_name)
        self._clock = clock or (lambda: datetime.now(self._tz))
        self._key_prefix = key_prefix.rstrip(":")
        self._reservation_ttl = max(int(reservation_ttl_seconds), 1)
        self._session_ttl = max(int(session_ttl_seconds), 1)
        self._daily_ttl = max(int(daily_ttl_seconds), 1)
        self._warnings: tuple[str, ...] = ()
        self._logger = logger or _LOGGER

    @property
    def price(self) -> ModelPrice:
        return self._price

    @property
    def warnings(self) -> tuple[str, ...]:
        return self._warnings

    def _get_client(self) -> Any:
        if self._client is None:
            import redis.asyncio as redis

            self._client = redis.from_url(str(self._redis_url), decode_responses=True)
        return self._client

    def _usage_key(self, tier: str, bucket: str) -> str:
        return f"{self._key_prefix}:usage:{tier}:{bucket}"

    def _reservation_key(self, request_id: str) -> str:
        return f"{self._key_prefix}:res:{request_id}"

    def _today(self) -> str:
        return self._clock().astimezone(self._tz).date().isoformat()

    def _bucket_specs(
        self, session_id: str | None, user_id: int | str | None
    ) -> list[tuple[str, str, int, int, int, str]]:
        """返回 (tier, key, ttl, token_limit(-1 不检查), cost_limit_micro, code)。"""

        today = self._today()
        specs: list[tuple[str, str, int, int, int, str]] = []
        if session_id is not None:
            specs.append(
                (
                    "session",
                    self._usage_key("session", str(session_id)),
                    self._session_ttl,
                    self._limits.session_token_limit,
                    _to_micro(self._limits.session_cost_limit),
                    SESSION_BUDGET_EXCEEDED,
                )
            )
        if user_id is not None:
            specs.append(
                (
                    "user_daily",
                    self._usage_key("user_daily", f"{user_id}:{today}"),
                    self._daily_ttl,
                    self._limits.user_daily_token_limit,
                    _to_micro(self._limits.user_daily_cost_limit),
                    USER_DAILY_BUDGET_EXCEEDED,
                )
            )
        specs.append(
            (
                "global_daily",
                self._usage_key("global_daily", today),
                self._daily_ttl,
                -1,
                _to_micro(self._limits.global_daily_cost_limit),
                GLOBAL_DAILY_BUDGET_EXCEEDED,
            )
        )
        return specs

    def _backend_error(self, operation: str, request_id: str, exc: Exception) -> BudgetExceededError:
        self._logger.error(
            "llm_budget_backend_unavailable",
            extra={"operation": operation, "request_id": request_id, "error": type(exc).__name__},
        )
        return BudgetExceededError(
            BUDGET_BACKEND_UNAVAILABLE,
            "backend",
            "预算计数服务不可用，已拒绝新的收费模型调用",
        )

    @staticmethod
    def _budget_error(code: str, tier: str, kind: str, projected: str, limit: str) -> BudgetExceededError:
        label = _TIER_LABELS.get(tier, tier)
        if kind == "token":
            message = f"{label} token 额度已用尽（{projected}/{limit}）"
        else:
            message = f"{label} 费用额度已用尽（{_format_cost(projected)}/{_format_cost(limit)}）"
        return BudgetExceededError(code, tier, message)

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
        specs = self._bucket_specs(session_id, user_id)
        args: list[Any] = [
            reserved_tokens,
            _to_micro(reserved_cost),
            int(self._limits.warning_ratio * 100),
            len(specs),
            self._reservation_ttl,
        ]
        for tier, key, ttl, token_limit, cost_limit_micro, code in specs:
            args.extend([tier, key, ttl, token_limit, cost_limit_micro, code])
        try:
            result = await self._get_client().eval(self.RESERVE_SCRIPT, 1, self._reservation_key(request_id), *args)
        except Exception as exc:  # noqa: BLE001 - 失败关闭，禁止静默超支
            raise self._backend_error("reserve", request_id, exc) from exc
        items = [_text(item) for item in (result or [])]
        if not items:
            raise self._backend_error("reserve", request_id, RuntimeError("empty redis response"))
        if items[0] == "err":
            if len(items) > 1 and items[1] == "duplicate":
                raise ValueError(f"重复的预算预占请求：{request_id}")
            if items[1] == "budget" and len(items) >= 8:
                raise self._budget_error(items[2], items[3], items[5], items[6], items[7])
            raise self._backend_error("reserve", request_id, RuntimeError("unexpected redis response"))
        warnings = tuple(items[1:])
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
            warnings=warnings,
        )

    async def settle(
        self,
        request_id: str,
        *,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int = 0,
        image_tokens: int = 0,
        cost: Decimal | None = None,
    ) -> Settlement:
        actual_tokens = input_tokens + image_tokens + output_tokens
        if cost is not None:
            actual_cost = max(Decimal(cost), Decimal("0")).quantize(_COST_QUANT)
        else:
            actual_cost = self._price.cost(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_input_tokens,
                image_tokens=image_tokens,
            )
        try:
            result = await self._get_client().eval(
                self.SETTLE_SCRIPT,
                1,
                self._reservation_key(request_id),
                input_tokens,
                output_tokens,
                image_tokens,
                _to_micro(actual_cost),
            )
        except Exception as exc:  # noqa: BLE001 - 失败关闭并记录
            raise self._backend_error("settle", request_id, exc) from exc
        items = [_text(item) for item in (result or [])]
        if not items:
            raise self._backend_error("settle", request_id, RuntimeError("empty redis response"))
        if items[0] == "err":
            if len(items) > 1 and items[1] == "missing":
                raise ValueError(f"未找到预算预占：{request_id}")
            raise self._backend_error("settle", request_id, RuntimeError("unexpected redis response"))
        return Settlement(
            request_id=request_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            image_tokens=image_tokens,
            tokens=actual_tokens,
            cost=actual_cost,
            currency=self._price.currency,
            price_version=self._price.version,
            tripped=tuple(items[1:]),
        )

    async def release(self, request_id: str) -> None:
        try:
            await self._get_client().eval(self.RELEASE_SCRIPT, 1, self._reservation_key(request_id))
        except Exception as exc:  # noqa: BLE001 - 不掩盖原始模型调用错误，但记录并等待 TTL 回收
            self._logger.error(
                "llm_budget_release_failed",
                extra={"request_id": request_id, "error": type(exc).__name__},
            )

    async def usage(self, tier: str, bucket: str) -> Usage:
        values = await self._get_client().hmget(self._usage_key(tier, bucket), "tokens", "cost")
        tokens = int(values[0] or 0) if values else 0
        cost_micro = int(values[1] or 0) if values and len(values) > 1 else 0
        return Usage(tokens=max(tokens, 0), cost=max(_from_micro(cost_micro), Decimal("0")))
