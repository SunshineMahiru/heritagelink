"""Worker 任务处理器：作品分析任务调用智能体状态图（P3-26~P3-28）。"""

from __future__ import annotations

from collections.abc import Mapping

from app.agent.bootstrap import build_agent_stack
from app.services.tasks import TaskPermanentError, TaskRecord

TASK_TYPE_ANALYSIS = "work_analysis"


def build_worker_handlers(stack) -> dict[str, object]:
    store = stack.store
    runtime = stack.runtime

    async def handle_work_analysis(task: TaskRecord) -> Mapping[str, object] | None:
        payload = task.payload or {}
        work_id = payload.get("work_id")
        session_id = payload.get("session_id")
        if not isinstance(work_id, int) or not isinstance(session_id, int):
            raise TaskPermanentError("INVALID_PAYLOAD", "分析任务缺少 work_id 或 session_id")
        session = await store.get_session(session_id)
        if session is None:
            raise TaskPermanentError("SESSION_NOT_FOUND", "分析任务关联会话不存在")
        context = session.context or {}
        if session.status == "completed":
            return {"work_id": work_id, "analysis_id": context.get("analysis_id")}
        if session.status == "failed":
            raise TaskPermanentError(
                str(task.error_code or "ANALYSIS_FAILED"), str(task.error_message or "作品分析失败")
            )
        state = await runtime.run(session_id, input_data={"message": None}) or {}
        session = await store.get_session(session_id)
        if state.get("status") == "failed" or (session is not None and session.status == "failed"):
            error = state.get("error") or {}
            raise TaskPermanentError(
                str(error.get("code") or "ANALYSIS_FAILED"),
                str(error.get("message") or "作品分析失败"),
            )
        analysis_id = state.get("analysis_id")
        if analysis_id is None and session is not None:
            analysis_id = (session.context or {}).get("analysis_id")
        return {"work_id": work_id, "analysis_id": analysis_id}

    return {TASK_TYPE_ANALYSIS: handle_work_analysis}


def build_stack_for_worker(settings, *, database, storage=None, publisher=None, metrics=None):
    return build_agent_stack(
        settings=settings,
        database=database,
        storage=storage,
        publisher=publisher,
        metrics=metrics,
    )


__all__ = ["build_worker_handlers", "build_stack_for_worker"]
