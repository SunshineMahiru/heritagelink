"""高成本任务配额（P3-12，接口规范第 13 节）。

- 每用户高成本执行任务 30 次/小时（滑动窗口，仅队列受理成功后计数）；
- 同时运行中的高成本任务最多 3 个，超过并发上限返回 40903；
- 校验失败、权限不足与幂等重放不调用 ``record``，不计入配额。
"""

from __future__ import annotations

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
            active = await self._active_counter(user_id)
            if active >= self._max_concurrent:
                raise ApiError(
                    409,
                    40903,
                    f"同时运行的高成本任务已达上限（{self._max_concurrent} 个），请等待已有任务完成",
                )

    async def record(self, user_id: int) -> None:
        await self._limiter.consume(self.key(user_id), self._limit, self._window_seconds)
