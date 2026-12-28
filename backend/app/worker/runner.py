"""独立 Worker 与 Redis Streams 唤醒队列（P3-31）。

运行方式：``python -m app.worker.runner``（需要 DATABASE_URL 与 REDIS_URL）。
Redis Streams 只做任务 ID 的投递与消费组确认，任务状态、租约与重试以 PostgreSQL 为准；
Worker 每轮先执行恢复扫描（把租约过期的任务重新排队或置为失败），再认领并执行任务。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping

from app.core.config import Settings, get_settings
from app.core.observability import configure_logging
from app.db.session import Database
from app.db.task_store import SqlAlchemyTaskStore
from app.services.tasks import TaskHandler, TaskRecord, TaskWorker

STREAM_NAME = "heritagelink:tasks"
GROUP_NAME = "heritagelink-workers"


class RedisStreamTaskQueue:
    """Redis Streams 任务队列（消费组 + ACK）。"""

    def __init__(
        self,
        redis_url: str,
        *,
        stream: str = STREAM_NAME,
        group: str = GROUP_NAME,
        socket_timeout_seconds: float = 15.0,
    ) -> None:
        from redis.asyncio import Redis

        # socket_timeout 必须严格大于 XREADGROUP 的 block 时间，避免正常空轮询被当成异常刷屏。
        self._redis = Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_timeout=max(15.0, float(socket_timeout_seconds)),
            socket_connect_timeout=5.0,
        )
        self._stream = stream
        self._group = group

    async def ensure_group(self) -> None:
        try:
            await self._redis.xgroup_create(self._stream, self._group, id="0", mkstream=True)
        except Exception as exc:  # noqa: BLE001 - BUSYGROUP 表示消费组已存在
            if "BUSYGROUP" not in str(exc):
                raise

    async def publish(self, task_id: int) -> str:
        return str(await self._redis.xadd(self._stream, {"task_id": str(task_id)}))

    async def read(self, consumer: str, *, block_ms: int = 2000, count: int = 10) -> list[tuple[str, int]]:
        entries = await self._redis.xreadgroup(self._group, consumer, {self._stream: ">"}, count=count, block=block_ms)
        results: list[tuple[str, int]] = []
        for _, messages in entries or []:
            for message_id, fields in messages:
                raw = fields.get("task_id")
                if raw is not None and str(raw).isdigit():
                    results.append((str(message_id), int(raw)))
        return results

    async def ack(self, message_id: str) -> None:
        await self._redis.xack(self._stream, self._group, message_id)

    async def close(self) -> None:
        await self._redis.aclose()


class WorkerRuntime:
    """Worker 运行循环：恢复扫描 + Streams 唤醒 + 空闲时定时扫描数据库。"""

    def __init__(
        self,
        worker: TaskWorker,
        queue: RedisStreamTaskQueue,
        *,
        poll_interval_seconds: float = 5.0,
        logger: logging.Logger | None = None,
    ) -> None:
        self._worker = worker
        self._queue = queue
        self._poll_interval = poll_interval_seconds
        self._logger = logger or logging.getLogger("heritagelink.worker")
        self._running = True

    def stop(self) -> None:
        self._running = False

    async def run_once(self) -> int:
        await self._worker.recover()
        processed = await self._worker.run_until_idle(max_tasks=20)
        if processed == 0:
            entries = await self._queue.read(self._worker.worker_id, block_ms=int(self._poll_interval * 1000), count=10)
            for message_id, _ in entries:
                await self._queue.ack(message_id)
            processed = await self._worker.run_until_idle(max_tasks=20)
        return processed

    async def run_forever(self) -> None:
        await self._queue.ensure_group()
        try:
            while self._running:
                try:
                    await self.run_once()
                except TimeoutError:
                    # 阻塞读取超时是空闲轮询的正常路径：不打印堆栈、不额外 sleep。
                    continue
                except Exception as exc:  # noqa: BLE001 - 单轮异常不能让 Worker 退出
                    if type(exc).__name__ == "TimeoutError":
                        continue
                    self._logger.exception("worker_loop_error")
                    await asyncio.sleep(self._poll_interval)
        finally:
            await self._queue.close()


def build_worker_from_settings(
    settings: Settings,
    handlers: Mapping[str, TaskHandler],
    *,
    on_progress: Callable[[str, TaskRecord], None] | None = None,
) -> WorkerRuntime:
    if not settings.database_url:
        raise RuntimeError("Worker 需要配置 DATABASE_URL")
    if not settings.redis_url:
        raise RuntimeError("Worker 需要配置 REDIS_URL")
    database = Database(settings.database_url)
    store = SqlAlchemyTaskStore(database)
    worker = TaskWorker(store, handlers, on_progress=on_progress)
    poll_interval = 5.0
    queue = RedisStreamTaskQueue(settings.redis_url, socket_timeout_seconds=max(15.0, poll_interval * 2 + 5))
    return WorkerRuntime(worker, queue, poll_interval_seconds=poll_interval)


async def _main() -> None:  # pragma: no cover - 进程入口，依赖真实数据库与 Redis
    configure_logging()
    settings = get_settings()
    logger = logging.getLogger("heritagelink.worker")
    from app.agent.bootstrap import build_agent_stack
    from app.core.observability import MetricsRegistry, start_metrics_http_server
    from app.db.session import Database
    from app.services.ws_events import WsEventPublisher, build_event_bus
    from app.storage.objects import build_object_storage
    from app.worker.handlers import build_worker_handlers

    metrics = MetricsRegistry()
    metrics_server = None
    if settings.worker_metrics_port > 0:
        metrics_server = await start_metrics_http_server(
            metrics, host=settings.worker_metrics_host, port=settings.worker_metrics_port
        )
        logger.info(
            "worker_metrics_server_started",
            extra={"metrics_host": settings.worker_metrics_host, "metrics_port": settings.worker_metrics_port},
        )
    database = Database(settings.database_url)
    storage = build_object_storage(settings)
    stack = build_agent_stack(
        settings=settings,
        database=database,
        storage=storage,
        publisher=WsEventPublisher(build_event_bus(settings), clock=None),
        metrics=metrics,
    )
    runtime = build_worker_from_settings(
        settings,
        build_worker_handlers(stack),
        on_progress=lambda event, task: logger.info(
            "task_event", extra={"event": event, "task_id": task.id, "task_type": task.task_type, "status": task.status}
        ),
    )
    try:
        await runtime.run_forever()
    finally:
        if metrics_server is not None:
            metrics_server.close()
            await metrics_server.wait_closed()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())
