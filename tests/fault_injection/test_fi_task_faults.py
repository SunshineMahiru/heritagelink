"""FI-01~FI-04：异步任务终止恢复、入队失败补投、重复投递与重试死信（P4-16）。

对应架构设计 10.1 与测试计划 4.10；以真实 ``TaskService`` / ``TaskWorker`` / ``WorkerRuntime``
配合内存 TaskStore 与可注入队列，验证任务状态、租约、尝试历史与重复消费去重。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fixtures import (
    InjectionQueue,
    InMemoryTaskStore,
    MutableClock,
    SqliteTaskDatabase,
    publish_safely,
    run,
)

from app.db.task_store import SqlAlchemyTaskStore
from app.services.tasks import TaskPermanentError, TaskRecord, TaskService, TaskWorker
from app.worker.runner import WorkerRuntime


def _env() -> tuple[MutableClock, InMemoryTaskStore, TaskService]:
    clock = MutableClock()
    store = InMemoryTaskStore()
    return clock, store, TaskService(store, clock=clock)


def test_fi01_worker_terminated_task_recovered_after_lease_expiry() -> None:
    clock, store, service = _env()
    executions: list[tuple[int, int]] = []

    async def handler(task: TaskRecord) -> dict[str, Any]:
        executions.append((task.id, task.attempt_count))
        return {
            "work_id": task.payload.get("work_id"),
            "analysis_version": "analysis-v1",
        }

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1, task_type="work_analysis", payload={"work_id": 7}
        )
        # 模拟 Worker 领取任务后进程被强制终止（只完成认领，不写结果、不释放租约）
        claimed = await store.claim_next("worker-dead", clock.now, lease_seconds=60)
        assert (
            claimed is not None
            and claimed.status == "running"
            and claimed.attempt_count == 1
        )
        assert executions == []

        # 租约未过期前恢复扫描不介入
        clock.advance(seconds=30)
        assert await store.recover_expired(clock.now) == 0

        # 租约过期后恢复扫描重新排队，新 Worker 认领并成功
        clock.advance(seconds=31)
        assert await store.recover_expired(clock.now) == 1
        assert store.tasks[task.id].status == "queued"
        assert store.tasks[task.id].worker_id is None

        worker = TaskWorker(
            store, {"work_analysis": handler}, worker_id="worker-new", clock=clock
        )
        finished = await worker.run_once()
        assert finished is not None and finished.status == "succeeded"
        assert finished.attempt_count == 2
        assert finished.payload["result"] == {
            "work_id": 7,
            "analysis_version": "analysis-v1",
        }
        assert executions == [(task.id, 2)]  # 业务处理器只执行一次，无重复结果

        attempts = await store.attempts_for(task.id)
        assert [
            (item.attempt_no, item.status, item.worker_id) for item in attempts
        ] == [
            (1, "failed", "worker-dead"),
            (2, "succeeded", "worker-new"),
        ]
        assert attempts[0].error_code == "LEASE_EXPIRED"
        assert attempts[1].error_code is None

    run(scenario())


def test_fi01_production_sql_task_store_recover_path() -> None:
    """FI-01 真实生产路径：TaskWorker.recover() → SqlAlchemyTaskStore.recover_expired 执行真实 SQL。

    修复「测试只断言夹具自带的 InMemoryTaskStore.recover_expired」问题（B-QA-05）：
    故意把生产 recover_expired 改成空操作时，本用例会直接失败。
    """

    clock = MutableClock()
    database = SqliteTaskDatabase()
    try:
        store = SqlAlchemyTaskStore(database)  # type: ignore[arg-type]
        worker = TaskWorker(store, {}, worker_id="worker-new", clock=clock)

        # 任务 1：attempt 1/3，租约在 now 之后过期 → 恢复后应重新 queued 且清空 worker/lease
        database.seed_task(
            task_id=1,
            status="running",
            attempt_count=1,
            max_attempts=3,
            lease_expires_at=clock.now + timedelta(seconds=60),
            now=clock.now,
        )
        # 任务 2：已达最大尝试次数，租约已过期 → 恢复后应直接 failed(LEASE_EXPIRED)
        database.seed_task(
            task_id=2,
            status="running",
            attempt_count=3,
            max_attempts=3,
            lease_expires_at=clock.now + timedelta(seconds=30),
            now=clock.now,
        )

        async def scenario() -> None:
            # 租约未过期：恢复扫描不介入
            clock.advance(seconds=10)
            assert await worker.recover() == 0
            assert database.task_row(1)["status"] == "running"
            assert database.task_row(2)["status"] == "running"
            assert any("UPDATE async_tasks" in sql for sql in database.executed)

            # 任务 2 租约过期（attempt_count=max_attempts）→ failed；任务 1 尚未过期
            clock.advance(seconds=25)
            assert await worker.recover() == 1
            failed = database.task_row(2)
            assert failed["status"] == "failed"
            assert failed["error_code"] == "LEASE_EXPIRED"
            assert failed["finished_at"] is not None
            assert database.attempt_rows(2)[0]["status"] == "failed"
            assert database.attempt_rows(2)[0]["error_code"] == "LEASE_EXPIRED"

            # 任务 1 租约过期（attempt_count<max_attempts）→ queued 待重新认领
            clock.advance(seconds=30)
            assert await worker.recover() == 1
            queued = database.task_row(1)
            assert queued["status"] == "queued"
            assert queued["worker_id"] is None
            assert queued["lease_expires_at"] is None
            assert queued["heartbeat_at"] is None
            attempts = await store.attempts_for(1)
            assert len(attempts) == 1 and attempts[0].status == "failed"
            assert attempts[0].error_code == "LEASE_EXPIRED"

            # 再次扫描不重复计数
            assert await worker.recover() == 0

        run(scenario())
    finally:
        database.close()


def test_fi01_lease_expired_at_max_attempts_marks_failed_without_retry() -> None:
    clock, store, service = _env()

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1, task_type="work_analysis", payload={}, max_attempts=1
        )
        claimed = await store.claim_next("worker-dead", clock.now, lease_seconds=10)
        assert claimed is not None
        clock.advance(seconds=11)

        assert await store.recover_expired(clock.now) == 1
        failed = store.tasks[task.id]
        assert failed.status == "failed"
        assert failed.error_code == "LEASE_EXPIRED"
        assert failed.finished_at == clock.now

        # 失败终态不可再次认领
        assert await store.claim_next("worker-new", clock.now, lease_seconds=10) is None
        assert await store.recover_expired(clock.now) == 0

    run(scenario())


def test_fi01_heartbeat_prevents_false_recovery() -> None:
    clock, store, service = _env()

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1, task_type="work_analysis", payload={}
        )
        worker = TaskWorker(
            store,
            {"work_analysis": lambda item: _noop()},
            worker_id="worker-alive",
            clock=clock,
        )
        claimed = await store.claim_next(worker.worker_id, clock.now, lease_seconds=60)
        assert claimed is not None

        clock.advance(seconds=40)
        assert await worker.heartbeat(task.id) is True
        # 初始租约（+60s）已接近但心跳已续至 +100s
        clock.advance(seconds=30)
        assert await store.recover_expired(clock.now) == 0
        assert store.tasks[task.id].status == "running"

        # 他人无法冒领心跳
        assert (
            await store.heartbeat(task.id, "other-worker", clock.now, lease_seconds=60)
            is False
        )
        clock.advance(seconds=31)
        assert await store.recover_expired(clock.now) == 1
        assert store.tasks[task.id].status == "queued"

    run(scenario())


async def _noop() -> None:
    return None


def test_fi02_queue_publish_failure_keeps_task_queued_and_worker_scan_picks_up() -> (
    None
):
    clock, store, service = _env()
    queue = InjectionQueue()
    processed: list[int] = []

    async def handler(task: TaskRecord) -> dict[str, Any]:
        processed.append(task.id)
        return {"ok": True}

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1, task_type="work_analysis", payload={"work_id": 9}
        )
        queue.fail_publish_for.add(task.id)

        # 数据库主记录已提交，但 Redis 入队失败：任务仍为 queued，不丢失
        delivered = await publish_safely(queue, task.id)
        assert delivered is False
        assert store.tasks[task.id].status == "queued"
        assert queue.messages == []

        # Worker 每轮先恢复扫描并直接从数据库认领 queued 任务，不依赖 Streams 消息
        worker = TaskWorker(
            store,
            {"work_analysis": handler},
            worker_id="worker-1",
            clock=clock,
            lease_seconds=60,
        )
        runtime = WorkerRuntime(worker, queue, poll_interval_seconds=1)
        processed_count = await runtime.run_once()
        assert processed_count == 1
        assert store.tasks[task.id].status == "succeeded"
        assert processed == [task.id]

        # 无任务时轮询队列空转不报错
        assert await runtime.run_once() == 0

    run(scenario())


def test_fi03_duplicate_delivery_executes_once_and_acks_all_messages() -> None:
    clock, store, service = _env()
    queue = InjectionQueue()
    calls: list[int] = []

    async def handler(task: TaskRecord) -> dict[str, Any]:
        calls.append(task.id)
        return {"result_id": 42}

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1, task_type="work_analysis", payload={"work_id": 3}
        )
        first_message = await queue.publish(task.id)
        second_message = await queue.publish(task.id)
        assert first_message != second_message and len(queue.messages) == 2

        # 第一次运行直接经数据库完成任务（尚未消费 Streams 消息）
        worker = TaskWorker(
            store,
            {"work_analysis": handler},
            worker_id="worker-1",
            clock=clock,
            lease_seconds=60,
        )
        runtime = WorkerRuntime(worker, queue, poll_interval_seconds=1)
        assert await runtime.run_once() == 1
        assert store.tasks[task.id].status == "succeeded"
        assert calls == [task.id]

        # 重复消息仍在队列：下一轮读取并安全 ACK，不重复执行处理器
        assert await runtime.run_once() == 0
        assert sorted(queue.acked) == sorted([first_message, second_message])
        assert queue.messages == []
        assert calls == [task.id]
        assert len(await store.attempts_for(task.id)) == 1

    run(scenario())


def test_fi03_ack_failure_keeps_message_for_redelivery_without_reprocessing() -> None:
    clock, store, service = _env()
    queue = InjectionQueue()
    calls: list[int] = []

    async def handler(task: TaskRecord) -> dict[str, Any]:
        calls.append(task.id)
        return {"ok": True}

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1, task_type="work_analysis", payload={}
        )
        message_id = await queue.publish(task.id)
        worker = TaskWorker(
            store,
            {"work_analysis": handler},
            worker_id="worker-1",
            clock=clock,
            lease_seconds=60,
        )
        runtime = WorkerRuntime(worker, queue, poll_interval_seconds=1)

        assert await runtime.run_once() == 1  # 经数据库完成
        queue.fail_ack_for.add(message_id)
        # ACK 失败：WorkCache 循环异常向上传播，消息保留待重投，但任务已是 succeeded
        with pytest.raises(ConnectionError, match="ACK"):
            await runtime.run_once()
        assert queue.messages == [(message_id, task.id)]

        # 恢复 ACK 后重投：直接 ACK，任务不会再次执行
        queue.fail_ack_for.clear()
        assert await runtime.run_once() == 0
        assert queue.acked == [message_id] and queue.messages == []
        assert calls == [task.id]
        assert store.tasks[task.id].status == "succeeded"

    run(scenario())


def test_fi04_retry_backoff_exhaustion_and_dead_letter_evidence() -> None:
    clock, store, service = _env()
    attempts_seen: list[tuple[int, float]] = []

    async def flaky(task: TaskRecord) -> None:
        attempts_seen.append((task.attempt_count, clock.now.timestamp()))
        raise RuntimeError("模型推理服务超时")

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1,
            task_type="work_analysis",
            payload={"work_id": 5},
            max_attempts=3,
        )
        worker = TaskWorker(
            store,
            {"work_analysis": flaky},
            worker_id="worker-1",
            clock=clock,
            retry_base_seconds=5,
        )
        current = await worker.run_once()
        assert current is not None and current.status == "queued"
        assert current.available_at == clock.now + timedelta(seconds=5)
        assert current.error_code == "RuntimeError"
        assert await worker.run_once() is None  # 退避期内不可认领

        clock.advance(seconds=5)
        current = await worker.run_once()
        assert current is not None and current.status == "queued"
        assert current.attempt_count == 2
        assert current.available_at == clock.now + timedelta(seconds=10)

        clock.advance(seconds=10)
        exhausted = await worker.run_once()
        assert exhausted is not None and exhausted.status == "failed"
        assert exhausted.attempt_count == 3
        assert exhausted.error_code == "RuntimeError"
        assert exhausted.finished_at == clock.now

        history = await store.attempts_for(task.id)
        assert [(item.attempt_no, item.status) for item in history] == [
            (1, "failed"),
            (2, "failed"),
            (3, "failed"),
        ]
        assert all(item.error_message == "模型推理服务超时" for item in history)
        assert all(item.finished_at is not None for item in history)
        assert [round(item[0]) for item in attempts_seen] == [1, 2, 3]
        # 终态不可再消费
        assert await worker.run_once() is None
        assert await store.claim_next("worker-2", clock.now, lease_seconds=60) is None

    run(scenario())


def test_fi04_permanent_error_and_unknown_task_type_fail_fast() -> None:
    clock, store, service = _env()

    async def permanent(task: TaskRecord) -> None:
        raise TaskPermanentError("BUDGET_EXCEEDED", "预算已用尽，停止非必要调用")

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1, task_type="special", payload={}, max_attempts=3
        )
        worker = TaskWorker(
            store, {"special": permanent}, worker_id="worker-1", clock=clock
        )
        failed = await worker.run_once()
        assert failed is not None and failed.id == task.id
        assert failed.status == "failed" and failed.attempt_count == 1
        assert failed.error_code == "BUDGET_EXCEEDED"
        assert len(await store.attempts_for(task.id)) == 1

        unknown = await service.submit(
            requester_id=1, task_type="not_registered", payload={}, max_attempts=3
        )
        result = await worker.run_once()
        assert result is not None and result.id == unknown.id
        assert result.status == "failed" and result.error_code == "UNKNOWN_TASK_TYPE"
        assert result.attempt_count == 1

    run(scenario())


def test_fi04_transient_failure_then_success_records_history() -> None:
    clock, store, service = _env()
    calls: list[int] = []

    async def flaky(task: TaskRecord) -> dict[str, Any]:
        calls.append(task.attempt_count)
        if len(calls) == 1:
            raise ConnectionError("推理服务连接中断")
        return {"recovered": True}

    async def scenario() -> None:
        task = await service.submit(
            requester_id=1, task_type="work_analysis", payload={}, max_attempts=3
        )
        worker = TaskWorker(
            store,
            {"work_analysis": flaky},
            worker_id="worker-1",
            clock=clock,
            retry_base_seconds=5,
        )
        assert (await worker.run_once()).status == "queued"
        clock.advance(seconds=5)
        finished = await worker.run_once()
        assert finished is not None and finished.status == "succeeded"
        assert finished.payload["result"] == {"recovered": True}
        history = await store.attempts_for(task.id)
        assert [(item.attempt_no, item.status) for item in history] == [
            (1, "failed"),
            (2, "succeeded"),
        ]
        assert history[0].error_code == "ConnectionError"

    run(scenario())
