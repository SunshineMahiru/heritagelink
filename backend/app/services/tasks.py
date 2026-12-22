"""可恢复异步任务机制（P3-31）。

- 任务主记录状态：queued / running / succeeded / failed；每次执行写入尝试历史；
- 租约（lease）+ 心跳（heartbeat）：Worker 崩溃后租约过期的任务由恢复扫描重新排队，
  达到最大尝试次数后转 failed（死信留在任务主记录与尝试历史中，不丢弃）；
- 可重试异常按指数退避重新入队；``TaskPermanentError`` 不重试直接失败；
- 存储通过 ``TaskStore`` 协议抽象：生产使用 PostgreSQL（``SqlAlchemyTaskStore``），
  测试使用内存实现；Redis Streams 仅负责唤醒 Worker，任务状态以数据库为准。
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from app.core.errors import ApiError

TASK_STATUSES = ("queued", "running", "succeeded", "failed")
LEASE_SECONDS = 60
HEARTBEAT_SECONDS = 20
RETRY_BASE_SECONDS = 5


@dataclass
class TaskRecord:
    id: int
    task_type: str
    status: str
    requester_id: int
    payload: dict[str, Any] = field(default_factory=dict)
    resource_type: str | None = None
    resource_id: int | None = None
    idempotency_key: str | None = None
    attempt_count: int = 0
    max_attempts: int = 3
    available_at: datetime | None = None
    lease_expires_at: datetime | None = None
    heartbeat_at: datetime | None = None
    worker_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class TaskAttempt:
    task_id: int
    attempt_no: int
    worker_id: str | None
    status: str
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TaskPermanentError(Exception):
    """不可重试的任务错误（参数错误、权限不足、资源不存在、预算熔断等）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class TaskStore(Protocol):
    async def create_task(
        self,
        *,
        requester_id: int,
        task_type: str,
        payload: dict[str, Any],
        resource_type: str | None,
        resource_id: int | None,
        idempotency_key: str | None,
        max_attempts: int,
        now: datetime,
    ) -> TaskRecord: ...

    async def get_task(self, task_id: int) -> TaskRecord | None: ...

    async def get_by_idempotency(self, requester_id: int, task_type: str, key: str) -> TaskRecord | None: ...

    async def claim_next(self, worker_id: str, now: datetime, lease_seconds: int) -> TaskRecord | None: ...

    async def heartbeat(self, task_id: int, worker_id: str, now: datetime, lease_seconds: int) -> bool: ...

    async def mark_attempt_failed(
        self,
        task_id: int,
        worker_id: str,
        now: datetime,
        *,
        error_code: str,
        error_message: str,
        retry_at: datetime | None,
    ) -> TaskRecord: ...

    async def mark_succeeded(self, task_id: int, worker_id: str, now: datetime) -> TaskRecord: ...

    async def mark_failed(
        self, task_id: int, worker_id: str, now: datetime, *, error_code: str, error_message: str
    ) -> TaskRecord: ...

    async def recover_expired(self, now: datetime) -> int: ...

    async def attempts_for(self, task_id: int) -> list[TaskAttempt]: ...


def _format_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class TaskService:
    """任务提交与查询（幂等键按 requester + task_type 去重）。"""

    def __init__(self, store: TaskStore, *, clock: Callable[[], datetime] | None = None) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))

    async def submit(
        self,
        *,
        requester_id: int,
        task_type: str,
        payload: Mapping[str, Any] | None = None,
        resource_type: str | None = None,
        resource_id: int | None = None,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
    ) -> TaskRecord:
        if not task_type or len(task_type) > 50:
            raise ApiError(400, 40001, "任务类型不合法")
        if max_attempts < 1:
            raise ApiError(400, 40001, "最大尝试次数必须大于等于 1")
        if idempotency_key is not None:
            existing = await self._store.get_by_idempotency(requester_id, task_type, idempotency_key)
            if existing is not None:
                return existing
        return await self._store.create_task(
            requester_id=requester_id,
            task_type=task_type,
            payload=dict(payload or {}),
            resource_type=resource_type,
            resource_id=resource_id,
            idempotency_key=idempotency_key,
            max_attempts=max_attempts,
            now=self._clock(),
        )

    async def get(self, task_id: int) -> TaskRecord:
        task = await self._store.get_task(task_id)
        if task is None:
            raise ApiError(404, 40401, "任务不存在")
        return task

    async def recover_expired(self) -> int:
        return await self._store.recover_expired(self._clock())


TaskHandler = Callable[[TaskRecord], Awaitable[Mapping[str, Any] | None]]


class TaskWorker:
    """消费可恢复任务：认领 → 执行 → 成功/重试/死信；处理租约心跳与恢复。"""

    def __init__(
        self,
        store: TaskStore,
        handlers: Mapping[str, TaskHandler],
        *,
        worker_id: str | None = None,
        lease_seconds: int = LEASE_SECONDS,
        retry_base_seconds: int = RETRY_BASE_SECONDS,
        clock: Callable[[], datetime] | None = None,
        on_progress: Callable[[str, TaskRecord], None] | None = None,
    ) -> None:
        self._store = store
        self._handlers = dict(handlers)
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self._lease_seconds = lease_seconds
        self._retry_base_seconds = retry_base_seconds
        self._clock = clock or (lambda: datetime.now(UTC))
        self._on_progress = on_progress

    async def recover(self) -> int:
        return await self._store.recover_expired(self._clock())

    async def run_once(self) -> TaskRecord | None:
        now = self._clock()
        task = await self._store.claim_next(self.worker_id, now, self._lease_seconds)
        if task is None:
            return None
        self._notify("claimed", task)
        handler = self._handlers.get(task.task_type)
        if handler is None:
            return await self._fail(task, "UNKNOWN_TASK_TYPE", f"未注册的任务类型：{task.task_type}", permanent=True)
        try:
            result = await handler(task)
        except TaskPermanentError as exc:
            return await self._fail(task, exc.code, exc.message, permanent=True)
        except Exception as exc:  # noqa: BLE001 - 任务执行失败统一转为重试/死信，不中断 Worker
            return await self._fail(task, type(exc).__name__, str(exc)[:500])
        if result is not None:
            task.payload = {**task.payload, "result": dict(result)}
        finished = await self._store.mark_succeeded(task.id, self.worker_id, self._clock())
        self._notify("succeeded", finished)
        return finished

    async def _fail(self, task: TaskRecord, code: str, message: str, *, permanent: bool = False) -> TaskRecord:
        now = self._clock()
        if permanent or task.attempt_count >= task.max_attempts:
            finished = await self._store.mark_failed(
                task.id, self.worker_id, now, error_code=code, error_message=message
            )
            self._notify("failed", finished)
            return finished
        delay = self._retry_base_seconds * (2 ** max(task.attempt_count - 1, 0))
        retry_at = now + timedelta(seconds=delay)
        requeued = await self._store.mark_attempt_failed(
            task.id,
            self.worker_id,
            now,
            error_code=code,
            error_message=message,
            retry_at=retry_at,
        )
        self._notify("queued", requeued)
        return requeued

    async def heartbeat(self, task_id: int) -> bool:
        return await self._store.heartbeat(task_id, self.worker_id, self._clock(), self._lease_seconds)

    async def run_until_idle(self, *, max_tasks: int = 100) -> int:
        processed = 0
        while processed < max_tasks:
            result = await self.run_once()
            if result is None:
                break
            processed += 1
        return processed

    def _notify(self, event: str, task: TaskRecord) -> None:
        if self._on_progress is not None:
            self._on_progress(event, task)


class InProcessTaskQueue:
    """进程内唤醒队列；Redis Streams 实现采用相同接口，任务状态仍以 TaskStore 为准。"""

    def __init__(self) -> None:
        self._events: asyncio.Queue[int] = asyncio.Queue()

    async def publish(self, task_id: int) -> None:
        await self._events.put(task_id)

    async def get(self, timeout: float | None = None) -> int | None:
        try:
            if timeout is None:
                return await self._events.get()
            return await asyncio.wait_for(self._events.get(), timeout=timeout)
        except TimeoutError:
            return None
