"""P4-16 故障注入测试夹具：可控时钟、内存任务 Store 与可注入故障的队列替身。

不连接真实 PostgreSQL / Redis；用于在任意环境重复执行架构验证场景（FI-01~FI-09）。
真实 Docker Compose 环境执行步骤见本目录 README。
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from app.services.tasks import TaskAttempt, TaskRecord


class MutableClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 24, 10, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


class InMemoryTaskStore:
    """与 ``SqlAlchemyTaskStore`` 语义一致的内存实现：条件认领、租约心跳、重试与恢复扫描。"""

    def __init__(self) -> None:
        self.tasks: dict[int, TaskRecord] = {}
        self.attempts: list[TaskAttempt] = []
        self._next_id = 1

    async def create_task(
        self,
        *,
        requester_id,
        task_type,
        payload,
        resource_type,
        resource_id,
        idempotency_key,
        max_attempts,
        now,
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

    async def get_by_idempotency(
        self, requester_id: int, task_type: str, key: str
    ) -> TaskRecord | None:
        for task in self.tasks.values():
            if (
                task.requester_id == requester_id
                and task.task_type == task_type
                and task.idempotency_key == key
            ):
                return task
        return None

    def _claim_candidates(self, now: datetime) -> list[TaskRecord]:
        candidates = []
        for task in self.tasks.values():
            if (
                task.status == "queued"
                and task.available_at is not None
                and task.available_at <= now
            ):
                candidates.append(task)
            elif (
                task.status == "running"
                and task.lease_expires_at is not None
                and task.lease_expires_at < now
            ):
                candidates.append(task)
        return sorted(candidates, key=lambda item: (item.available_at or now, item.id))

    async def claim_next(
        self, worker_id: str, now: datetime, lease_seconds: int
    ) -> TaskRecord | None:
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
                task_id=task.id,
                attempt_no=updated.attempt_count,
                worker_id=worker_id,
                status="running",
                started_at=now,
            )
        )
        return updated

    async def heartbeat(
        self, task_id: int, worker_id: str, now: datetime, lease_seconds: int
    ) -> bool:
        task = self.tasks.get(task_id)
        if task is None or task.worker_id != worker_id or task.status != "running":
            return False
        self.tasks[task_id] = replace(
            task,
            heartbeat_at=now,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
        )
        return True

    def _finish_attempt(
        self,
        task_id: int,
        worker_id: str,
        now: datetime,
        status: str,
        code: str | None,
        message: str | None,
    ) -> None:
        for attempt in self.attempts:
            if (
                attempt.task_id == task_id
                and attempt.worker_id == worker_id
                and attempt.status == "running"
            ):
                attempt.status = status
                attempt.error_code = code
                attempt.error_message = message
                attempt.finished_at = now

    async def mark_succeeded(
        self, task_id: int, worker_id: str, now: datetime
    ) -> TaskRecord:
        task = self.tasks[task_id]
        self._finish_attempt(task_id, worker_id, now, "succeeded", None, None)
        updated = replace(
            task,
            status="succeeded",
            finished_at=now,
            lease_expires_at=None,
            error_code=None,
            error_message=None,
        )
        self.tasks[task_id] = updated
        return updated

    async def mark_failed(
        self,
        task_id: int,
        worker_id: str,
        now: datetime,
        *,
        error_code: str,
        error_message: str,
    ) -> TaskRecord:
        task = self.tasks[task_id]
        self._finish_attempt(
            task_id, worker_id, now, "failed", error_code, error_message
        )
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
            return await self.mark_failed(
                task_id,
                worker_id,
                now,
                error_code=error_code,
                error_message=error_message,
            )
        task = self.tasks[task_id]
        self._finish_attempt(
            task_id, worker_id, now, "failed", error_code, error_message
        )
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
            if (
                task.status == "running"
                and task.lease_expires_at is not None
                and task.lease_expires_at < now
            ):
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


class InjectionQueue:
    """模拟 Redis Streams 唤醒队列；可注入发布失败、重复消息与 ACK 失败。"""

    def __init__(self) -> None:
        self.messages: list[tuple[str, int]] = []
        self.acked: list[str] = []
        self.publish_calls: list[int] = []
        self.fail_publish_for: set[int] = set()
        self.fail_ack_for: set[str] = set()
        self._seq = 0

    async def ensure_group(self) -> None:
        return None

    async def publish(self, task_id: int) -> str:
        self.publish_calls.append(task_id)
        if task_id in self.fail_publish_for:
            raise ConnectionError("模拟 Redis 入队失败")
        self._seq += 1
        message_id = f"1800000000000-{self._seq}"
        self.messages.append((message_id, task_id))
        return message_id

    async def read(
        self, consumer: str, *, block_ms: int = 1000, count: int = 10
    ) -> list[tuple[str, int]]:
        del block_ms
        # 已投递未 ACK 的消息会被再次读取（模拟 PEL 重投）
        return list(self.messages[:count])

    async def ack(self, message_id: str) -> None:
        if message_id in self.fail_ack_for:
            raise ConnectionError("模拟 ACK 失败")
        self.acked.append(message_id)
        self.messages = [item for item in self.messages if item[0] != message_id]

    async def close(self) -> None:
        return None


async def publish_safely(queue: Any, task_id: int) -> bool:
    """入队失败时仅标记调度延迟，不改变数据库任务状态。"""

    try:
        await queue.publish(task_id)
        return True
    except ConnectionError:
        return False


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# 真实 SqlAlchemyTaskStore 的 SQLite 适配器（B-QA-05）
# ---------------------------------------------------------------------------
# 目的：让 FI-01 等租约/恢复用例执行生产 ``SqlAlchemyTaskStore.recover_expired`` 的真实 SQL 逻辑，
# 而不是只断言测试夹具自带的同内存实现。仅在测试进程内使用内存 SQLite 模拟 PostgreSQL 行语义，
# 不引入额外依赖，也不连接外部数据库。
class _SqliteResult:
    def __init__(self, rows: list[tuple], columns: list[str]) -> None:
        self._rows = rows
        self._columns = columns

    def scalars(self) -> "_SqliteScalars":
        return _SqliteScalars(self._rows)

    def mappings(self) -> "_SqliteMappings":
        return _SqliteMappings(self._rows, self._columns)

    def scalar_one(self):
        if len(self._rows) != 1:
            raise RuntimeError(f"expected 1 row, got {len(self._rows)}")
        return self._rows[0][0]

    def scalar_one_or_none(self):
        if not self._rows:
            return None
        if len(self._rows) != 1:
            raise RuntimeError(f"expected at most 1 row, got {len(self._rows)}")
        return self._rows[0][0]


class _SqliteScalars:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def all(self) -> list:
        return [row[0] for row in self._rows]


class _SqliteMappings:
    def __init__(self, rows: list[tuple], columns: list[str]) -> None:
        self._rows = rows
        self._columns = columns

    def all(self) -> list[dict[str, Any]]:
        return [dict(zip(self._columns, row, strict=True)) for row in self._rows]


class _SqliteAsyncSession:
    def __init__(self, database: "SqliteTaskDatabase") -> None:
        self._database = database
        self._connection = database.connection

    async def __aenter__(self) -> "_SqliteAsyncSession":
        return self

    async def __aexit__(self, *exc_info: Any) -> bool:
        await self.commit()
        return False

    async def execute(self, query: Any, params: dict[str, Any] | None = None) -> _SqliteResult:
        sql = str(query)
        cursor = self._connection.execute(sql, _encode_params(params or {}))
        self._database.executed.append(sql)
        if cursor.description is None:
            return _SqliteResult([], [])
        rows = cursor.fetchall()
        columns = [item[0] for item in cursor.description]
        return _SqliteResult(rows, columns)

    async def commit(self) -> None:
        self._connection.commit()

    async def rollback(self) -> None:
        self._connection.rollback()


def _encode_params(params: dict[str, Any]) -> dict[str, Any]:
    encoded: dict[str, Any] = {}
    for key, value in params.items():
        if isinstance(value, datetime):
            encoded[key] = value.astimezone(UTC).isoformat(sep=" ")
        else:
            encoded[key] = value
    return encoded


class SqliteTaskDatabase:
    """生产 ``SqlAlchemyTaskStore`` 可用的最小 Database 替身：以 SQLite 内存库执行真实 SQL。"""

    def __init__(self) -> None:
        import sqlite3

        self.connection = sqlite3.connect(":memory:", isolation_level=None)
        self.executed: list[str] = []
        self.connection.executescript(
            """
            CREATE TABLE async_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_type TEXT NOT NULL,
                status TEXT NOT NULL,
                requester_id INTEGER NOT NULL,
                payload TEXT NOT NULL DEFAULT '{}',
                resource_type TEXT,
                resource_id INTEGER,
                idempotency_key TEXT,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3,
                available_at TEXT,
                lease_expires_at TEXT,
                heartbeat_at TEXT,
                worker_id TEXT,
                error_code TEXT,
                error_message TEXT,
                started_at TEXT,
                finished_at TEXT,
                version INTEGER NOT NULL DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE async_task_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                attempt_no INTEGER NOT NULL,
                worker_id TEXT NOT NULL,
                status TEXT NOT NULL,
                error_code TEXT,
                error_message TEXT,
                started_at TEXT,
                finished_at TEXT
            );
            """
        )

    def session_factory(self) -> _SqliteAsyncSession:
        return _SqliteAsyncSession(self)

    def seed_task(
        self,
        *,
        task_id: int,
        status: str,
        attempt_count: int,
        max_attempts: int,
        lease_expires_at: datetime | None,
        worker_id: str | None = "worker-dead",
        now: datetime,
    ) -> None:
        encode = lambda value: value.astimezone(UTC).isoformat(sep=" ") if value else None  # noqa: E731
        self.connection.execute(
            "INSERT INTO async_tasks (id, task_type, status, requester_id, payload, attempt_count, max_attempts, "
            "available_at, lease_expires_at, heartbeat_at, worker_id, started_at, created_at, updated_at) "
            "VALUES (?, 'work_analysis', ?, 1, '{}', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                status,
                attempt_count,
                max_attempts,
                encode(now),
                encode(lease_expires_at),
                encode(now),
                worker_id,
                encode(now),
                encode(now),
                encode(now),
            ),
        )
        self.connection.execute(
            "INSERT INTO async_task_attempts (task_id, attempt_no, worker_id, status, started_at) "
            "VALUES (?, ?, ?, 'running', ?)",
            (task_id, attempt_count, worker_id or "worker-dead", encode(now)),
        )

    def task_row(self, task_id: int) -> dict[str, Any]:
        self.connection.row_factory = None
        cursor = self.connection.execute("SELECT * FROM async_tasks WHERE id = ?", (task_id,))
        row = cursor.fetchone()
        columns = [item[0] for item in cursor.description]
        assert row is not None
        return dict(zip(columns, row, strict=True))

    def attempt_rows(self, task_id: int) -> list[dict[str, Any]]:
        cursor = self.connection.execute(
            "SELECT task_id, attempt_no, worker_id, status, error_code, error_message, started_at, finished_at "
            "FROM async_task_attempts WHERE task_id = ? ORDER BY attempt_no",
            (task_id,),
        )
        columns = [item[0] for item in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]

    def close(self) -> None:
        self.connection.close()
