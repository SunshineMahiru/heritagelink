"""高成本任务配额（P3-12，接口规范第 13 节）。

- 每用户高成本执行任务 30 次/小时（滑动窗口，仅队列受理成功后计数）；
- 同时运行中的高成本任务最多 3 个，超过并发上限返回 40903；
- 校验失败、权限不足与幂等重放不调用 ``record``，不计入配额；
- 并发占位使用 ``reserve -> commit/release``：受理前占用预留槽位，受理成功后提交扣减次数，
  失败释放，避免并发创建同时通过检查后突破并发上限。
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

from app.core.errors import ApiError
from app.core.rate_limit import RateLimiter

HIGH_COST_TASK_LIMIT = 30
HIGH_COST_TASK_WINDOW_SECONDS = 3600
HIGH_COST_CONCURRENCY_LIMIT = 3


class TaskQuotaService:
    def __init__(
        self,
        limiter: RateLimiter,
        active_counter: Callable[[int], Awaitable[int]] | None = None,
        *,
        limit: int = HIGH_COST_TASK_LIMIT,
        window_seconds: int = HIGH_COST_TASK_WINDOW_SECONDS,
        max_concurrent: int = HIGH_COST_CONCURRENCY_LIMIT,
    ) -> None:
        self._limiter = limiter
        self._active_counter = active_counter
        self._limit = limit
        self._window_seconds = window_seconds
        self._max_concurrent = max_concurrent
        self._lock = asyncio.Lock()
        self._reservations: dict[int, int] = {}
        self._tokens: dict[str, tuple[int, int]] = {}
        self._token_counter = 0

    @staticmethod
    def key(user_id: int) -> str:
        return f"task:high_cost:{user_id}"

    async def check(self, user_id: int) -> None:
        preview = await self._limiter.peek(self.key(user_id), self._limit, self._window_seconds)
        if not preview.allowed:
            raise ApiError(
                429,
                42901,
                "高成本任务配额已用尽，请稍后再试",
                headers=preview.headers(),
            )
        if self._active_counter is not None:
            async with self._lock:
                reserved = self._reservations.get(user_id, 0)
            active = await self._active_counter(user_id)
            if active + reserved >= self._max_concurrent:
                raise ApiError(
                    409,
                    40903,
                    f"同时运行的高成本任务已达上限（{self._max_concurrent} 个），请等待已有任务完成",
                )

    async def reserve(self, user_id: int) -> str:
        """原子检查配额与并发槽位并占位；返回预留令牌，调用方必须 commit 或 release。"""

        async with self._lock:
            preview = await self._limiter.peek(self.key(user_id), self._limit, self._window_seconds)
            if not preview.allowed:
                raise ApiError(
                    429,
                    42901,
                    "高成本任务配额已用尽，请稍后再试",
                    headers=preview.headers(),
                )
            reserved = self._reservations.get(user_id, 0)
            active = await self._active_counter(user_id) if self._active_counter is not None else 0
            if active + reserved >= self._max_concurrent:
                raise ApiError(
                    409,
                    40903,
                    f"同时运行的高成本任务已达上限（{self._max_concurrent} 个），请等待已有任务完成",
                )
            self._token_counter += 1
            token = f"{user_id}:{self._token_counter}:{uuid.uuid4().hex[:8]}"
            self._reservations[user_id] = reserved + 1
            self._tokens[token] = (user_id, 1)
            return token

    async def commit(self, token: str) -> None:
        async with self._lock:
            entry = self._tokens.pop(token, None)
            if entry is None:
                return
            user_id, _ = entry
            remaining = max(0, self._reservations.get(user_id, 0) - 1)
            if remaining:
                self._reservations[user_id] = remaining
            else:
                self._reservations.pop(user_id, None)
        await self._limiter.consume(self.key(user_id), self._limit, self._window_seconds)

    async def release(self, token: str) -> None:
        async with self._lock:
            entry = self._tokens.pop(token, None)
            if entry is None:
                return
            user_id, _ = entry
            remaining = max(0, self._reservations.get(user_id, 0) - 1)
            if remaining:
                self._reservations[user_id] = remaining
            else:
                self._reservations.pop(user_id, None)

    async def record(self, user_id: int) -> None:
        await self._limiter.consume(self.key(user_id), self._limit, self._window_seconds)
