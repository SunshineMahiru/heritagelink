"""异步任务 PostgreSQL 存储（P3-31）：租约认领、心跳、尝试历史、重试与死信。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.session import Database
from app.services.tasks import TaskAttempt, TaskRecord

_COLUMNS = (
    "id, task_type, status, requester_id, payload, resource_type, resource_id, idempotency_key, "
    "attempt_count, max_attempts, available_at, lease_expires_at, heartbeat_at, worker_id, "
    "error_code, error_message, started_at, finished_at, version, created_at, updated_at"
)
_ATTEMPT_COLUMNS = "task_id, attempt_no, worker_id, status, error_code, error_message, started_at, finished_at"


def _task_from_row(row: Mapping[str, Any]) -> TaskRecord:
    data = dict(row)
    data["payload"] = dict(data.get("payload") or {})
    return TaskRecord(**data)


def _attempt_from_row(row: Mapping[str, Any]) -> TaskAttempt:
    return TaskAttempt(**dict(row))


class SqlAlchemyTaskStore:
    def __init__(self, database: Database) -> None:
        self._database = database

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
    ) -> TaskRecord:
        import json

        query = text(
            "INSERT INTO async_tasks (task_type, requester_id, resource_type, resource_id, payload, "
            "idempotency_key, max_attempts, available_at) "
            "VALUES (:task_type, :requester_id, :resource_type, :resource_id, CAST(:payload AS jsonb), "
            ":idempotency_key, :max_attempts, :now) RETURNING id"
        )
        params = {
            "task_type": task_type,
            "requester_id": requester_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "payload": json.dumps(payload, ensure_ascii=False),
            "idempotency_key": idempotency_key,
            "max_attempts": max_attempts,
            "now": now,
        }
        async with self._database.session_factory() as session:
            try:
                task_id = (await session.execute(query, params)).scalar_one()
                await session.commit()
            except IntegrityError:
                await session.rollback()
                assert idempotency_key is not None
                existing = await self.get_by_idempotency(requester_id, task_type, idempotency_key)
                if existing is None:
                    raise
                return existing
        task = await self.get_task(int(task_id))
        assert task is not None
        return task

    async def get_task(self, task_id: int) -> TaskRecord | None:
        query = text(f"SELECT {_COLUMNS} FROM async_tasks WHERE id = :task_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"task_id": task_id})).mappings().one_or_none()
        return _task_from_row(row) if row else None

    async def find_active_by_resource(
        self, *, task_type: str, resource_type: str, resource_id: int
    ) -> TaskRecord | None:
        query = text(
            f"SELECT {_COLUMNS} FROM async_tasks WHERE task_type = :task_type "
            "AND resource_type = :resource_type AND resource_id = :resource_id "
            "AND status IN ('queued', 'running', 'waiting') ORDER BY id DESC LIMIT 1"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {"task_type": task_type, "resource_type": resource_type, "resource_id": resource_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
        return _task_from_row(row) if row else None

    async def get_by_idempotency(self, requester_id: int, task_type: str, key: str) -> TaskRecord | None:
        query = text(
            f"SELECT {_COLUMNS} FROM async_tasks WHERE requester_id = :requester_id "
            "AND task_type = :task_type AND idempotency_key = :key"
        )
        async with self._database.session_factory() as session:
            row = (
                (await session.execute(query, {"requester_id": requester_id, "task_type": task_type, "key": key}))
                .mappings()
                .one_or_none()
            )
        return _task_from_row(row) if row else None

    async def claim_next(self, worker_id: str, now: datetime, lease_seconds: int) -> TaskRecord | None:
        from datetime import timedelta

        lease = now + timedelta(seconds=lease_seconds)
        claim_query = text(
            "WITH candidate AS ("
            "  SELECT id FROM async_tasks "
            "  WHERE (status = 'queued' AND available_at <= :now) "
            "     OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at < :now) "
            "  ORDER BY available_at ASC, id ASC FOR UPDATE SKIP LOCKED LIMIT 1"
            ") "
            "UPDATE async_tasks t SET status = 'running', worker_id = :worker_id, "
            "lease_expires_at = :lease, heartbeat_at = :now, started_at = COALESCE(t.started_at, :now), "
            "attempt_count = t.attempt_count + 1, version = t.version + 1, "
            "error_code = NULL, error_message = NULL "
            "FROM candidate c WHERE t.id = c.id RETURNING "
            + ", ".join(f"t.{col.strip()}" for col in _COLUMNS.split(","))
        )
        async with self._database.session_factory() as session:
            row = (
                (await session.execute(claim_query, {"worker_id": worker_id, "now": now, "lease": lease}))
                .mappings()
                .one_or_none()
            )
            if row is None:
                await session.rollback()
                return None
            await session.execute(
                text(
                    "UPDATE async_task_attempts SET status = 'failed', error_code = 'LEASE_EXPIRED', "
                    "error_message = '租约过期，任务被重新认领', finished_at = :now "
                    "WHERE task_id = :task_id AND status = 'running'"
                ),
                {"task_id": row["id"], "now": now},
            )
            await session.execute(
                text(
                    "INSERT INTO async_task_attempts (task_id, attempt_no, worker_id, status, started_at) "
                    "VALUES (:task_id, :attempt_no, :worker_id, 'running', :now)"
                ),
                {
                    "task_id": row["id"],
                    "attempt_no": row["attempt_count"],
                    "worker_id": worker_id,
                    "now": now,
                },
            )
            await session.commit()
        return _task_from_row(row)

    async def heartbeat(self, task_id: int, worker_id: str, now: datetime, lease_seconds: int) -> bool:
        from datetime import timedelta

        query = text(
            "UPDATE async_tasks SET heartbeat_at = :now, lease_expires_at = :lease "
            "WHERE id = :task_id AND worker_id = :worker_id AND status = 'running'"
        )
        async with self._database.session_factory() as session:
            result = await session.execute(
                query,
                {
                    "task_id": task_id,
                    "worker_id": worker_id,
                    "now": now,
                    "lease": now + timedelta(seconds=lease_seconds),
                },
            )
            await session.commit()
        return result.rowcount == 1

    async def _finish_attempt(
        self,
        session: Any,
        task_id: int,
        worker_id: str,
        now: datetime,
        status: str,
        error_code: str | None,
        error_message: str | None,
    ) -> None:
        await session.execute(
            text(
                "UPDATE async_task_attempts SET status = :status, error_code = :error_code, "
                "error_message = :error_message, finished_at = :now "
                "WHERE task_id = :task_id AND worker_id = :worker_id AND status = 'running'"
            ),
            {
                "status": status,
                "error_code": error_code,
                "error_message": error_message,
                "now": now,
                "task_id": task_id,
                "worker_id": worker_id,
            },
        )

    async def mark_succeeded(self, task_id: int, worker_id: str, now: datetime) -> TaskRecord:
        query = text(
            "UPDATE async_tasks SET status = 'succeeded', finished_at = :now, error_code = NULL, "
            "error_message = NULL, lease_expires_at = NULL, version = version + 1 "
            "WHERE id = :task_id AND worker_id = :worker_id AND status = 'running' RETURNING id"
        )
        async with self._database.session_factory() as session:
            updated = (
                await session.execute(query, {"task_id": task_id, "worker_id": worker_id, "now": now})
            ).scalar_one_or_none()
            if updated is None:
                raise RuntimeError("任务状态已变化，无法标记成功")
            await self._finish_attempt(session, task_id, worker_id, now, "succeeded", None, None)
            await session.commit()
        task = await self.get_task(task_id)
        assert task is not None
        return task

    async def mark_failed(
        self, task_id: int, worker_id: str, now: datetime, *, error_code: str, error_message: str
    ) -> TaskRecord:
        query = text(
            "UPDATE async_tasks SET status = 'failed', finished_at = :now, error_code = :error_code, "
            "error_message = :error_message, lease_expires_at = NULL, version = version + 1 "
            "WHERE id = :task_id AND worker_id = :worker_id AND status = 'running' RETURNING id"
        )
        async with self._database.session_factory() as session:
            updated = (
                await session.execute(
                    query,
                    {
                        "task_id": task_id,
                        "worker_id": worker_id,
                        "now": now,
                        "error_code": error_code,
                        "error_message": error_message,
                    },
                )
            ).scalar_one_or_none()
            if updated is None:
                raise RuntimeError("任务状态已变化，无法标记失败")
            await self._finish_attempt(session, task_id, worker_id, now, "failed", error_code, error_message)
            await session.commit()
        task = await self.get_task(task_id)
        assert task is not None
        return task

    async def mark_waiting(self, task_id: int, worker_id: str, now: datetime, *, phase: str, reason: str) -> TaskRecord:
        """任务进入挂起等待人工输入：释放租约与 Worker 占用，不标记成功也不消耗重试次数。"""

        query = text(
            "UPDATE async_tasks SET status = 'waiting', worker_id = NULL, lease_expires_at = NULL, "
            "heartbeat_at = NULL, error_code = :reason, error_message = :phase, version = version + 1 "
            "WHERE id = :task_id AND worker_id = :worker_id AND status = 'running' RETURNING id"
        )
        async with self._database.session_factory() as session:
            updated = (
                await session.execute(
                    query,
                    {"task_id": task_id, "worker_id": worker_id, "now": now, "phase": phase, "reason": reason},
                )
            ).scalar_one_or_none()
            if updated is None:
                await session.rollback()
                raise RuntimeError("任务状态已变化，无法标记挂起")
            await session.commit()
        task = await self.get_task(task_id)
        assert task is not None
        return task

    async def finalize_resumed_task(
        self,
        task_id: int,
        now: datetime,
        *,
        succeeded: bool,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> TaskRecord | None:
        """人工确认恢复执行后的终态落账：仅处理处于 waiting 的同一任务。"""

        if succeeded:
            query = text(
                "UPDATE async_tasks SET status = 'succeeded', finished_at = :now, error_code = NULL, "
                "error_message = NULL, version = version + 1 "
                "WHERE id = :task_id AND status = 'waiting' RETURNING id"
            )
        else:
            query = text(
                "UPDATE async_tasks SET status = 'failed', finished_at = :now, error_code = :error_code, "
                "error_message = :error_message, version = version + 1 "
                "WHERE id = :task_id AND status = 'waiting' RETURNING id"
            )
        async with self._database.session_factory() as session:
            updated = (
                await session.execute(
                    query,
                    {
                        "task_id": task_id,
                        "now": now,
                        "error_code": error_code or "ANALYSIS_FAILED",
                        "error_message": error_message or "作品分析失败",
                    },
                )
            ).scalar_one_or_none()
            if updated is None:
                await session.rollback()
                return None
            await session.execute(
                text(
                    "UPDATE async_task_attempts SET status = :status, error_code = :error_code, "
                    "error_message = :error_message, finished_at = :now "
                    "WHERE task_id = :task_id AND status = 'running'"
                ),
                {
                    "status": "succeeded" if succeeded else "failed",
                    "error_code": None if succeeded else (error_code or "ANALYSIS_FAILED"),
                    "error_message": None if succeeded else (error_message or "作品分析失败"),
                    "task_id": task_id,
                    "now": now,
                },
            )
            await session.commit()
        return await self.get_task(task_id)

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
        query = text(
            "UPDATE async_tasks SET status = 'queued', available_at = :retry_at, worker_id = NULL, "
            "lease_expires_at = NULL, heartbeat_at = NULL, error_code = :error_code, "
            "error_message = :error_message, version = version + 1 "
            "WHERE id = :task_id AND worker_id = :worker_id AND status = 'running' RETURNING id"
        )
        async with self._database.session_factory() as session:
            updated = (
                await session.execute(
                    query,
                    {
                        "task_id": task_id,
                        "worker_id": worker_id,
                        "retry_at": retry_at,
                        "error_code": error_code,
                        "error_message": error_message,
                    },
                )
            ).scalar_one_or_none()
            if updated is None:
                raise RuntimeError("任务状态已变化，无法重新入队")
            await self._finish_attempt(session, task_id, worker_id, now, "failed", error_code, error_message)
            await session.commit()
        task = await self.get_task(task_id)
        assert task is not None
        return task

    async def recover_expired(self, now: datetime) -> int:
        async with self._database.session_factory() as session:
            failed_rows = (
                (
                    await session.execute(
                        text(
                            "UPDATE async_tasks SET status = 'failed', finished_at = :now, "
                            "error_code = 'LEASE_EXPIRED', error_message = '任务租约过期且达到最大尝试次数', "
                            "lease_expires_at = NULL, version = version + 1 "
                            "WHERE status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at < :now "
                            "AND attempt_count >= max_attempts RETURNING id"
                        ),
                        {"now": now},
                    )
                )
                .scalars()
                .all()
            )
            for task_id in failed_rows:
                await session.execute(
                    text(
                        "UPDATE async_task_attempts SET status = 'failed', error_code = 'LEASE_EXPIRED', "
                        "error_message = '租约过期', finished_at = :now WHERE task_id = :task_id AND status = 'running'"
                    ),
                    {"task_id": task_id, "now": now},
                )
            queued_rows = (
                (
                    await session.execute(
                        text(
                            "UPDATE async_tasks SET status = 'queued', available_at = :now, worker_id = NULL, "
                            "lease_expires_at = NULL, heartbeat_at = NULL, version = version + 1 "
                            "WHERE status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at < :now "
                            "AND attempt_count < max_attempts RETURNING id"
                        ),
                        {"now": now},
                    )
                )
                .scalars()
                .all()
            )
            for task_id in queued_rows:
                await session.execute(
                    text(
                        "UPDATE async_task_attempts SET status = 'failed', error_code = 'LEASE_EXPIRED', "
                        "error_message = '租约过期，等待恢复扫描重新入队', finished_at = :now "
                        "WHERE task_id = :task_id AND status = 'running'"
                    ),
                    {"task_id": task_id, "now": now},
                )
            await session.commit()
        return len(failed_rows) + len(queued_rows)

    async def attempts_for(self, task_id: int) -> list[TaskAttempt]:
        query = text(
            f"SELECT {_ATTEMPT_COLUMNS} FROM async_task_attempts WHERE task_id = :task_id " "ORDER BY attempt_no ASC"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, {"task_id": task_id})).mappings().all()
        return [_attempt_from_row(row) for row in rows]
