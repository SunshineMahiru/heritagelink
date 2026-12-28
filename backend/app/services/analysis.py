"""作品分析任务服务（P3-03 / P3-31 / P3-28，接口规范 3.10~3.12）。

受理分析任务时创建关联智能体会话、将作品条件更新为 ``analyzing`` 并提交可恢复异步任务；
Worker 消费任务调用智能体状态图，成功写入 ``work_analysis`` 并把作品置为 ``analyzed``，
失败由运行时回退作品为 ``draft``。查询接口不消耗配额，可用于 WebSocket 断线补偿。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from app.agent.prompt_registry import get_prompt
from app.core.errors import ApiError
from app.core.permissions import require_inheritor, require_owner
from app.schemas.agent import AnalysisTaskCreateRequest
from app.services.agent import AgentSessionRecord, AgentStore, serialize_work_analysis
from app.services.tasks import TaskRecord, TaskService

TASK_TYPE_ANALYSIS = "work_analysis"


class AnalysisTaskLookup(Protocol):
    async def find_active_by_resource(
        self, *, task_type: str, resource_type: str, resource_id: int
    ) -> TaskRecord | None: ...

    async def get_by_idempotency(self, requester_id: int, task_type: str, key: str) -> TaskRecord | None: ...


def serialize_analysis_task(task: TaskRecord, session: AgentSessionRecord | None) -> dict[str, Any]:
    payload = task.payload or {}
    work_id = payload.get("work_id") if isinstance(payload.get("work_id"), int) else task.resource_id
    session_id = (
        payload.get("session_id") if isinstance(payload.get("session_id"), int) else (session.id if session else None)
    )
    status = task.status
    if status == "queued":
        phase = "queued"
    elif status == "running":
        phase = "analyzing"
        if session is not None and session.phase not in {"queued", "created", "completed", "failed"}:
            phase = session.phase
    elif status == "succeeded":
        phase = "completed"
    else:
        phase = "failed"
    if status == "succeeded":
        progress = 1.0
    elif status == "queued":
        progress = 0.0
    else:
        progress = float(session.progress or 0.0) if session is not None else 0.0
    error = None
    if status == "failed":
        error = {
            "code": task.error_code or "ANALYSIS_FAILED",
            "message": task.error_message or "作品分析失败",
        }
    return {
        "task_id": task.id,
        "work_id": work_id,
        "session_id": session_id,
        "status": status,
        "phase": phase,
        "progress": round(progress, 4),
        "current_step": session.current_step if session is not None else None,
        "result_work_id": work_id if status == "succeeded" else None,
        "error": error,
        "created_at": _iso(task.created_at),
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
    }


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class AnalysisService:
    def __init__(
        self,
        store: AgentStore,
        task_service: TaskService,
        task_lookup: AnalysisTaskLookup,
        *,
        enqueue: Callable[[int], Awaitable[None]] | None = None,
        clock: Callable[[], datetime] | None = None,
        quota: Any | None = None,
        url_signer: Callable[[str | None], str | None] | None = None,
    ) -> None:
        self._store = store
        self._tasks = task_service
        self._task_lookup = task_lookup
        self._enqueue = enqueue
        self._clock = clock or (lambda: datetime.now(UTC))
        self._quota = quota
        self._url_signer = url_signer

    async def _serialize_with_session(self, task: TaskRecord) -> dict[str, Any]:
        payload = task.payload or {}
        session_id = payload.get("session_id")
        session = await self._store.get_session(session_id) if isinstance(session_id, int) else None
        return serialize_analysis_task(task, session)

    async def create_analysis_task(
        self,
        principal: Any,
        work_id: int,
        payload: AnalysisTaskCreateRequest,
        *,
        idempotency_key: str,
    ) -> dict[str, Any]:
        require_inheritor(principal)
        profile = await self._store.get_inheritor_profile(principal.user.id)
        if profile is None or not profile[1]:
            raise ApiError(403, 40302, "传承人认证状态不满足要求")
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        if work.status not in {"draft", "analyzed"} or work.status != payload.expected_status:
            raise ApiError(409, 40903, "作品当前状态不允许提交分析任务")
        images = await self._store.images_for_work(work_id)
        if not images:
            raise ApiError(409, 40903, "作品缺少有效图片，无法分析")

        existing_idempotent = await self._task_lookup.get_by_idempotency(
            principal.user.id, TASK_TYPE_ANALYSIS, idempotency_key
        )
        if existing_idempotent is not None:
            return await self._serialize_with_session(existing_idempotent)
        active = await self._task_lookup.find_active_by_resource(
            task_type=TASK_TYPE_ANALYSIS, resource_type="work", resource_id=work_id
        )
        if active is not None:
            return await self._serialize_with_session(active)
        quota_token = None
        if self._quota is not None:
            reserve = getattr(self._quota, "reserve", None)
            if callable(reserve):
                quota_token = await reserve(principal.user.id)
            else:
                await self._quota.check(principal.user.id)

        now = self._clock()
        session = await self._store.create_session(
            user_id=principal.user.id,
            work_id=work_id,
            session_type="analysis",
            status="active",
            phase="queued",
            context={
                "role": "inheritor",
                "is_certified": True,
                "knowledge_top_k": payload.knowledge_top_k,
                "task_id": None,
                "previous_work_status": work.status,
            },
            current_step="排队中",
            prompt_version=get_prompt("analysis").prompt_version,
            now=now,
        )
        try:
            await self._store.transition_work_status(
                work_id=work_id, expected_status=payload.expected_status, new_status="analyzing"
            )
            task = await self._tasks.submit(
                requester_id=principal.user.id,
                task_type=TASK_TYPE_ANALYSIS,
                payload={
                    "work_id": work_id,
                    "session_id": session.id,
                    "knowledge_top_k": payload.knowledge_top_k,
                },
                resource_type="work",
                resource_id=work_id,
                idempotency_key=idempotency_key,
                max_attempts=3,
            )
        except Exception:
            try:
                current = await self._store.get_work(work_id)
                if current is not None and current.status == "analyzing":
                    await self._store.transition_work_status(
                        work_id=work_id, expected_status="analyzing", new_status=payload.expected_status
                    )
            except Exception:  # noqa: BLE001 - 回滚失败保留原始异常
                pass
            await self._store.update_session(
                session.id,
                {"status": "failed", "phase": "failed", "current_step": "任务受理失败"},
                now=self._clock(),
            )
            if self._quota is not None and quota_token is not None:
                release = getattr(self._quota, "release", None)
                if callable(release):
                    await release(quota_token)
            raise
        context = dict(session.context or {})
        context["task_id"] = task.id
        session = await self._store.update_session(session.id, {"context": context}, now=self._clock())
        if self._quota is not None:
            if quota_token is not None:
                commit = getattr(self._quota, "commit", None)
                if callable(commit):
                    await commit(quota_token)
                else:
                    await self._quota.record(principal.user.id)
            else:
                await self._quota.record(principal.user.id)
        if self._enqueue is not None:
            try:
                await asyncio.wait_for(self._enqueue(task.id), timeout=2.0)
            except Exception:  # noqa: BLE001 - 入队唤醒失败保留 queued，由 Worker 定时扫描补投
                pass
        return serialize_analysis_task(task, session)

    async def get_analysis_task(self, principal: Any, task_id: int) -> dict[str, Any]:
        task = await self._tasks.get(task_id)
        if principal.user.role != "admin" and task.requester_id != principal.user.id:
            raise ApiError(403, 40303, "不是资源所有者或参与者")
        return await self._serialize_with_session(task)

    async def get_work_analysis(self, principal: Any, work_id: int) -> dict[str, Any]:
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        if principal.user.role != "admin":
            require_owner(principal, work.inheritor_user_id)
        get_latest = getattr(self._store, "get_latest_analysis_session", None)
        if callable(get_latest):
            latest_session = await get_latest(work_id)
            if (
                latest_session is not None
                and latest_session.status == "active"
                and latest_session.phase not in {"completed", "failed"}
            ):
                # 分析尚未完成（含等待工艺确认），不暴露未生成完整建议的中间记录。
                raise ApiError(409, 40903, "分析尚未完成，请等待任务结束后查看报告")
        record = await self._store.get_work_analysis(work_id)
        if record is None:
            raise ApiError(409, 40903, "尚无成功分析结果")
        return serialize_work_analysis(record, self._url_signer)
