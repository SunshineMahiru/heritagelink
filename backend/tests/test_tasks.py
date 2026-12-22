"""P3-31 可恢复异步任务测试：幂等提交、重试、死信、永久错误与租约恢复。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from app.services.tasks import (
    TaskAttempt,
    TaskPermanentError,
    TaskRecord,
    TaskService,
    TaskWorker,
)


class MutableClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class InMemoryTaskStore:
    def __init__(self) -> None:
        self.tasks: dict[int, TaskRecord] = {}
        self.attempts: list[TaskAttempt] = []
        self._next_id = 1

    async def create_task(
        self, *, requester_id, task_type, payload, resource_type, resource_id, idempotency_key, max_attempts, now
    ) -> TaskRecord:
        task = TaskRecord(
            id=self._next_id,
            task_type=task_type,
            status="queued",
            requester_id=requester_id,
            payload=dict(payload),
            resource_type=resource_type,
            resource_id=resource_id,
            idempotency_key=idempotency_key,
            max_attempts=max_attempts,
            available_at=now,
            created_at=now,
            updated_at=now,
        )
        self._next_id += 1
        self.tasks[task.id] = task
        return task

    async def get_task(self, task_id: int) -> TaskRecord | None:
        return self.tasks.get(task_id)

    async def get_by_idempotency(self, requester_id: int, task_type: str, key: str) -> TaskRecord | None:
        for task in self.tasks.values():
            if task.requester_id == requester_id and task.task_type == task_type and task.idempotency_key == key:
                return task
        return None

    def _claim_candidates(self, now: datetime) -> list[TaskRecord]:
        candidates = []
        for task in self.tasks.values():
            if task.status == "queued" and task.available_at is not None and task.available_at <= now:
                candidates.append(task)
            elif task.status == "running" and task.lease_expires_at is not None and task.lease_expires_at < now:
                candidates.append(task)
        return sorted(candidates, key=lambda item: (item.available_at or now, item.id))

    async def claim_next(self, worker_id: str, now: datetime, lease_seconds: int) -> TaskRecord | None:
        candidates = self._claim_candidates(now)
        if not candidates:
            return None
        task = candidates[0]
        for attempt in self.attempts:
            if attempt.task_id == task.id and attempt.status == "running":
                attempt.status = "failed"
                attempt.error_code = "LEASE_EXPIRED"
                attempt.finished_at = now
        updated = replace(
            task,
            status="running",
            worker_id=worker_id,
            attempt_count=task.attempt_count + 1,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            heartbeat_at=now,
            started_at=task.started_at or now,
            error_code=None,
            error_message=None,
            updated_at=now,
            version=task.version + 1,
        )
        self.tasks[task.id] = updated
        self.attempts.append(
            TaskAttempt(
                task_id=task.id, attempt_no=updated.attempt_count, worker_id=worker_id, status="running", started_at=now
            )
        )
        return updated

    async def heartbeat(self, task_id: int, worker_id: str, now: datetime, lease_seconds: int) -> bool:
        task = self.tasks.get(task_id)
        if task is None or task.worker_id != worker_id or task.status != "running":
            return False
        self.tasks[task_id] = replace(task, heartbeat_at=now, lease_expires_at=now + timedelta(seconds=lease_seconds))
        return True

    def _finish_attempt(
        self, task_id: int, worker_id: str, now: datetime, status: str, code: str | None, message: str | None
    ):
        for attempt in self.attempts:
            if attempt.task_id == task_id and attempt.worker_id == worker_id and attempt.status == "running":
                attempt.status = status
                attempt.error_code = code
                attempt.error_message = message
                attempt.finished_at = now

    async def mark_succeeded(self, task_id: int, worker_id: str, now: datetime) -> TaskRecord:
        task = self.tasks[task_id]
        self._finish_attempt(task_id, worker_id, now, "succeeded", None, None)
        updated = replace(
            task, status="succeeded", finished_at=now, lease_expires_at=None, error_code=None, error_message=None
        )
        self.tasks[task_id] = updated
        return updated

    async def mark_failed(
        self, task_id: int, worker_id: str, now: datetime, *, error_code: str, error_message: str
    ) -> TaskRecord:
        task = self.tasks[task_id]
        self._finish_attempt(task_id, worker_id, now, "failed", error_code, error_message)
        updated = replace(
            task,
            status="failed",
            finished_at=now,
            lease_expires_at=None,
            error_code=error_code,
            error_message=error_message,
        )
        self.tasks[task_id] = updated
        return updated

    async def mark_attempt_failed(
        self,
        task_id: int,
        worker_id: str,
        now: datetime,
        *,
        error_code: str,
        error_message: str,
        retry_at: datetime | None,
    ) -> TaskRecord:
        if retry_at is None:
            return await self.mark_failed(task_id, worker_id, now, error_code=error_code, error_message=error_message)
        task = self.tasks[task_id]
        self._finish_attempt(task_id, worker_id, now, "failed", error_code, error_message)
        updated = replace(
            task,
            status="queued",
            available_at=retry_at,
            worker_id=None,
            lease_expires_at=None,
            heartbeat_at=None,
            error_code=error_code,
            error_message=error_message,
        )
        self.tasks[task_id] = updated
        return updated

    async def recover_expired(self, now: datetime) -> int:
        count = 0
        for task in list(self.tasks.values()):
            if task.status == "running" and task.lease_expires_at is not None and task.lease_expires_at < now:
                count += 1
                if task.attempt_count >= task.max_attempts:
                    self.tasks[task.id] = replace(
                        task,
                        status="failed",
                        finished_at=now,
                        error_code="LEASE_EXPIRED",
                        error_message="租约过期",
                        lease_expires_at=None,
                    )
                else:
                    self.tasks[task.id] = replace(
                        task,
                        status="queued",
                        available_at=now,
                        worker_id=None,
                        lease_expires_at=None,
                        heartbeat_at=None,
                    )
        return count

    async def attempts_for(self, task_id: int) -> list[TaskAttempt]:
        return [attempt for attempt in self.attempts if attempt.task_id == task_id]


def _env() -> tuple[MutableClock, InMemoryTaskStore, TaskService]:
    clock = MutableClock()
    store = InMemoryTaskStore()
    return clock, store, TaskService(store, clock=clock)


def test_task_submit_idempotent() -> None:
    _, _, service = _env()

    async def scenario() -> None:
        first = await service.submit(
            requester_id=1, task_type="work_analysis", payload={"work_id": 1}, idempotency_key="k1"
        )
        second = await service.submit(
            requester_id=1, task_type="work_analysis", payload={"work_id": 1}, idempotency_key="k1"
        )
        assert first.id == second.id
        other = await service.submit(
            requester_id=2, task_type="work_analysis", payload={"work_id": 1}, idempotency_key="k1"
        )
        assert other.id != first.id

    asyncio.run(scenario())


def test_worker_success_and_attempt_history() -> None:
    clock, store, service = _env()
    seen: list[int] = []

    async def handler(task: TaskRecord) -> dict[str, Any]:
        seen.append(task.id)
        return {"ok": True}

    async def scenario() -> None:
        task = await service.submit(requester_id=1, task_type="work_analysis", payload={"work_id": 5})
        worker = TaskWorker(store, {"work_analysis": handler}, worker_id="w1", clock=clock)
        finished = await worker.run_once()
        assert finished is not None
        assert finished.status == "succeeded"
        assert finished.payload["result"] == {"ok": True}
        assert finished.attempt_count == 1
        assert seen == [task.id]
        attempts = await store.attempts_for(task.id)
        assert len(attempts) == 1 and attempts[0].status == "succeeded"
        assert await worker.run_once() is None

    asyncio.run(scenario())


def test_worker_retry_backoff_then_success() -> None:
    clock, store, service = _env()
    calls: list[int] = []

    async def handler(task: TaskRecord) -> None:
        calls.append(task.attempt_count)
        if len(calls) == 1:
            raise RuntimeError("推理服务超时")

    async def scenario() -> None:
        task = await service.submit(requester_id=1, task_type="work_analysis", payload={})
        worker = TaskWorker(store, {"work_analysis": handler}, worker_id="w1", clock=clock, retry_base_seconds=5)
        failed_once = await worker.run_once()
        assert failed_once is not None
        assert failed_once.status == "queued"
        assert failed_once.error_code == "RuntimeError"
        assert failed_once.available_at == clock.now + timedelta(seconds=5)
        # 还没到重试时间，不能被认领
        assert await worker.run_once() is None

        clock.now += timedelta(seconds=5)
        finished = await worker.run_once()
        assert finished is not None and finished.status == "succeeded"
        assert finished.attempt_count == 2
        attempts = await store.attempts_for(task.id)
        assert [attempt.status for attempt in attempts] == ["failed", "succeeded"]

    asyncio.run(scenario())


def test_worker_exhausts_attempts_and_permanent_error() -> None:
    clock, store, service = _env()

    async def always_fail(task: TaskRecord) -> None:
        raise ValueError("持续失败")

    async def permanent_fail(task: TaskRecord) -> None:
        raise TaskPermanentError("BUDGET_EXCEEDED", "预算已用尽")

    async def scenario() -> None:
        task = await service.submit(requester_id=1, task_type="work_analysis", payload={}, max_attempts=3)
        worker = TaskWorker(store, {"work_analysis": always_fail}, worker_id="w1", clock=clock)
        current = task
        for index in range(3):
            current = await worker.run_once()
            if index < 2:
                assert current is not None and current.status == "queued"
                clock.now += timedelta(seconds=5 * (2**index))
        assert current is not None and current.status == "failed"
        assert current.attempt_count == 3
        assert len(await store.attempts_for(task.id)) == 3

        permanent = await service.submit(requester_id=1, task_type="special", payload={}, max_attempts=3)
        worker2 = TaskWorker(store, {"special": permanent_fail}, worker_id="w2", clock=clock)
        result = await worker2.run_once()
        assert result is not None and result.id == permanent.id and result.status == "failed"
        assert result.error_code == "BUDGET_EXCEEDED"
        assert result.attempt_count == 1

        unknown = await service.submit(requester_id=1, task_type="unknown_type", payload={})
        worker3 = TaskWorker(store, {}, worker_id="w3", clock=clock)
        result = await worker3.run_once()
        assert result is not None and result.id == unknown.id and result.status == "failed"
        assert result.error_code == "UNKNOWN_TASK_TYPE"

    asyncio.run(scenario())


def test_lease_expiry_recovery_and_heartbeat() -> None:
    clock, store, service = _env()

    async def scenario() -> None:
        task = await service.submit(requester_id=1, task_type="work_analysis", payload={}, max_attempts=2)
        worker1 = TaskWorker(
            store, {"work_analysis": lambda task: asyncio.sleep(0, result=None)}, worker_id="w1", clock=clock
        )
        claimed = await store.claim_next("w1", clock.now, lease_seconds=60)
        assert claimed is not None and claimed.status == "running"

        # 心跳续租后未过期，不应被恢复
        clock.now += timedelta(seconds=30)
        assert await worker1.heartbeat(task.id) is True
        assert await store.recover_expired(clock.now + timedelta(seconds=30)) == 0

        # 租约过期：恢复扫描重新排队，下一 Worker 重新认领并成功
        clock.now += timedelta(seconds=61)
        assert await store.recover_expired(clock.now) == 1
        assert store.tasks[task.id].status == "queued"
        finished = await worker1.run_once()
        assert finished is not None and finished.status == "succeeded"
        assert finished.attempt_count == 2
        assert [attempt.status for attempt in await store.attempts_for(task.id)] == ["failed", "succeeded"]

        # 达到最大尝试次数后租约过期直接进入失败（死信）
        task2 = await service.submit(requester_id=1, task_type="work_analysis", payload={}, max_attempts=1)
        await store.claim_next("w9", clock.now, lease_seconds=10)
        clock.now += timedelta(seconds=11)
        assert await store.recover_expired(clock.now) == 1
        assert store.tasks[task2.id].status == "failed"
        assert store.tasks[task2.id].error_code == "LEASE_EXPIRED"

    asyncio.run(scenario())
