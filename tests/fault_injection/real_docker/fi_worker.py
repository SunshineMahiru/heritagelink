"""P4-16 真实 Docker 故障注入专用 Worker 进程。

在真实容器内运行公开仓 ``SqlAlchemyTaskStore`` + ``TaskWorker`` + ``RedisStreamTaskQueue`` +
``WorkerRuntime``（与生产 Worker 相同实现），注册确定性探针任务类型，用于在真实
PostgreSQL/Redis 与真实 Docker 启停下观察租约恢复、重试死信、依赖不可用等行为。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

sys.path.insert(0, "/app/backend")

from sqlalchemy import text  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.db.session import Database  # noqa: E402
from app.db.task_store import SqlAlchemyTaskStore  # noqa: E402
from app.services.tasks import TaskPermanentError, TaskRecord, TaskWorker  # noqa: E402
from app.worker.runner import RedisStreamTaskQueue, WorkerRuntime  # noqa: E402

WORKER_ID = os.environ.get("WORKER_ID", "p4-16-worker-a")
POLL_SECONDS = float(os.environ.get("WORKER_POLL_SECONDS", "1.0"))


async def ensure_probe_table(database: Database) -> None:
    async with database.session_factory() as session:
        await session.execute(
            text(
                "CREATE TABLE IF NOT EXISTS fi_probe_log ("
                "id BIGSERIAL PRIMARY KEY, task_id BIGINT NOT NULL, attempt INTEGER, "
                "worker_id TEXT, event TEXT NOT NULL, payload JSONB NOT NULL DEFAULT '{}'::jsonb, "
                "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
        )
        await session.commit()


def build_handlers(database: Database):
    async def log_event(task: TaskRecord, event: str, extra: dict | None = None) -> None:
        payload = {"tag": task.payload.get("tag"), "task_type": task.task_type, **(extra or {})}
        async with database.session_factory() as session:
            await session.execute(
                text(
                    "INSERT INTO fi_probe_log (task_id, attempt, worker_id, event, payload) "
                    "VALUES (:task_id, :attempt, :worker_id, :event, CAST(:payload AS jsonb))"
                ),
                {
                    "task_id": task.id,
                    "attempt": task.attempt_count,
                    "worker_id": WORKER_ID,
                    "event": event,
                    "payload": json.dumps(payload, ensure_ascii=False),
                },
            )
            await session.commit()
        _emit("probe_event", task_id=task.id, attempt=task.attempt_count, probe_event=event, tag=payload.get("tag"))

    async def fi_probe(task: TaskRecord) -> dict:
        await log_event(task, "started")
        await asyncio.sleep(float(task.payload.get("sleep", 0.2)))
        await log_event(task, "succeeded")
        return {"echo": task.payload.get("tag"), "worker": WORKER_ID, "attempt": task.attempt_count}

    async def fi_retry(task: TaskRecord) -> dict:
        await log_event(task, "error", {"error": "simulated_dependency_failure"})
        raise RuntimeError("simulated_dependency_failure")

    async def fi_perm(task: TaskRecord) -> dict:
        await log_event(task, "error", {"error": "PERMANENT_BAD_INPUT"})
        raise TaskPermanentError("PERMANENT_BAD_INPUT", "模拟永久失败（不重试）")

    return {"fi_probe": fi_probe, "fi_retry": fi_retry, "fi_perm": fi_perm}


def _emit(kind: str, **fields) -> None:
    record = {"ts": __import__("datetime").datetime.now(__import__("datetime").UTC).isoformat(), "event": kind, **fields}
    print(json.dumps(record, ensure_ascii=False), flush=True)


async def main() -> None:
    settings = Settings(
        _env_file=None,
        app_env="development",
        app_base_url="http://backend:8000",
        database_url=os.environ["DATABASE_URL"],
        redis_url=os.environ["REDIS_URL"],
    )
    database = Database(settings.database_url)
    await ensure_probe_table(database)
    store = SqlAlchemyTaskStore(database)
    handlers = build_handlers(database)

    def on_progress(event: str, task: TaskRecord) -> None:
        _emit(
            "task_event",
            progress_event=event,
            task_id=task.id,
            task_type=task.task_type,
            status=task.status,
            attempt=task.attempt_count,
            error_code=task.error_code,
        )

    worker = TaskWorker(store, handlers, worker_id=WORKER_ID, on_progress=on_progress)
    queue = RedisStreamTaskQueue(settings.redis_url)
    runtime = WorkerRuntime(worker, queue, poll_interval_seconds=POLL_SECONDS)
    _emit("worker_started", worker_id=WORKER_ID, poll_seconds=POLL_SECONDS)
    await runtime.run_forever()


if __name__ == "__main__":
    asyncio.run(main())
