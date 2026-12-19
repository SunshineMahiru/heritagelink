"""接口限流（P3-02 / 接口规范第 13 节）。

限流存储优先使用 Redis（多进程共享）；未配置 ``REDIS_URL`` 时降级为单进程内存实现，
便于本地开发与自动化测试。认证接口只使用其中两类窗口：

- 滑动窗口风格：``peek`` 只读检查，``consume`` 检查并记录一次请求；
- 计数口径由调用方控制（如验证码仅发送成功计数、登录仅失败计入标识配额）。
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings


@dataclass(frozen=True)
class RateLimitResult:
    """一次限流判定结果，供响应头与 429 的 ``Retry-After`` 使用。"""

    allowed: bool
    limit: int
    remaining: int
    reset_after: int

    def headers(self) -> dict[str, str]:
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(self.reset_after),
        }
        if not self.allowed:
            headers["Retry-After"] = str(max(1, self.reset_after))
        return headers


class RateLimiter(Protocol):
    async def peek(self, key: str, limit: int, window_seconds: int) -> RateLimitResult: ...

    async def consume(self, key: str, limit: int, window_seconds: int) -> RateLimitResult: ...


class InMemoryRateLimiter:
    """单进程滑动窗口限流器（每个键保存窗口内的请求时间戳）。"""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._events: dict[str, deque[float]] = {}

    def _prune(self, key: str, window_seconds: int, now: float) -> deque[float]:
        events = self._events.setdefault(key, deque())
        cutoff = now - window_seconds
        while events and events[0] <= cutoff:
            events.popleft()
        if not events:
            self._events.pop(key, None)
            events = deque()
        return events

    def _evaluate(self, key: str, limit: int, window_seconds: int, now: float) -> RateLimitResult:
        events = self._prune(key, window_seconds, now)
        count = len(events)
        if count == 0:
            return RateLimitResult(allowed=True, limit=limit, remaining=limit, reset_after=0)
        oldest = events[0]
        reset_after = max(1, math.ceil(oldest + window_seconds - now))
        if count >= limit:
            return RateLimitResult(allowed=False, limit=limit, remaining=0, reset_after=reset_after)
        return RateLimitResult(allowed=True, limit=limit, remaining=limit - count, reset_after=reset_after)

    async def peek(self, key: str, limit: int, window_seconds: int) -> RateLimitResult:
        now = self._clock()
        events = self._prune(key, window_seconds, now)
        count = len(events)
        if count == 0:
            return RateLimitResult(allowed=True, limit=limit, remaining=limit, reset_after=0)
        reset_after = max(1, math.ceil(events[0] + window_seconds - now))
        remaining = max(0, limit - count)
        return RateLimitResult(allowed=count < limit, limit=limit, remaining=remaining, reset_after=reset_after)

    async def consume(self, key: str, limit: int, window_seconds: int) -> RateLimitResult:
        now = self._clock()
        result = self._evaluate(key, limit, window_seconds, now)
        if result.allowed:
            self._events.setdefault(key, deque()).append(now)
            remaining = max(0, result.remaining - 1)
            return RateLimitResult(allowed=True, limit=limit, remaining=remaining, reset_after=result.reset_after)
        return result


class RedisRateLimiter:
    """Redis 固定窗口计数器：键 ``rl:{key}``，首次写入设置过期时间。"""

    KEY_PREFIX = "rl:"

    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._client = None

    def _get_client(self):
        if self._client is None:
            import redis.asyncio as redis

            self._client = redis.from_url(self._redis_url, decode_responses=True)
        return self._client

    async def peek(self, key: str, limit: int, window_seconds: int) -> RateLimitResult:
        client = self._get_client()
        redis_key = self.KEY_PREFIX + key
        count = int(await client.get(redis_key) or 0)
        ttl = int(await client.ttl(redis_key))
        reset_after = ttl if ttl > 0 else 0
        return RateLimitResult(
            allowed=count < limit,
            limit=limit,
            remaining=max(0, limit - count),
            reset_after=reset_after,
        )

    async def consume(self, key: str, limit: int, window_seconds: int) -> RateLimitResult:
        client = self._get_client()
        redis_key = self.KEY_PREFIX + key
        count = int(await client.incr(redis_key))
        if count == 1:
            await client.expire(redis_key, window_seconds)
        ttl = int(await client.ttl(redis_key))
        reset_after = ttl if ttl > 0 else window_seconds
        return RateLimitResult(
            allowed=count <= limit,
            limit=limit,
            remaining=max(0, limit - count),
            reset_after=reset_after,
        )


def build_rate_limiter(settings: Settings) -> RateLimiter:
    """按配置构造限流器：有 REDIS_URL 用 Redis，否则单进程内存实现。"""

    if settings.redis_url:
        return RedisRateLimiter(settings.redis_url)
    return InMemoryRateLimiter()


def merge_rate_headers(*results: RateLimitResult) -> dict[str, str]:
    """多条限流规则同时生效时，取剩余额度最小的一条写入响应头。"""

    if not results:
        return {}
    # 有规则已拦截时优先使用被拦截规则（携带 Retry-After），否则取剩余额度最小的一条。
    strictest = min(results, key=lambda item: (item.allowed, item.remaining, -item.reset_after))
    return strictest.headers()
