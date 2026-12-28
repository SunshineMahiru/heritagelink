"""Worker 任务处理器：作品分析任务调用智能体状态图（P3-26~P3-28）。"""

from __future__ import annotations

from collections.abc import Mapping

from app.agent.bootstrap import build_agent_stack
from app.services.tasks import TaskDeferred, TaskPermanentError, TaskRecord, TaskRetryableError

TASK_TYPE_ANALYSIS = "work_analysis"
# 参数/权限/业务拒绝类错误不重试；模型超时、限流、下游临时不可用按 max_attempts 指数退避重试。
PERMANENT_ERROR_CODES = frozenset(
    {
        "INVALID_ARGUMENTS",
        "INVALID_IMAGE",
        "IMAGE_SOURCE_NOT_ALLOWED",
        "IMAGE_TOO_LARGE",
        "FORBIDDEN",
        "WORK_NOT_FOUND",
        "WORK_NOT_READY",
        "BUDGET_EXCEEDED",
        "INVALID_PRICING_INPUT",
        "ANALYSIS_NOT_READY",
        "SESSION_NOT_FOUND",
    }
)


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
            last_error = context.get("last_error") if isinstance(context, dict) else None
            code = (
                str(last_error.get("code"))
                if isinstance(last_error, dict) and last_error.get("code")
                else str(task.error_code or "ANALYSIS_FAILED")
            )
            message = (
                str(last_error.get("message"))
                if isinstance(last_error, dict) and last_error.get("message")
                else str(task.error_message or "作品分析失败")
            )
            if code in PERMANENT_ERROR_CODES:
                raise TaskPermanentError(code, message)
            raise TaskRetryableError(code, message)
        state = await runtime.run(session_id, input_data={"message": None}) or {}
        session = await store.get_session(session_id)
        latest_context = (session.context if session is not None else None) or {}
        if state.get("status") == "waiting_input":
            # 低置信度等待工艺确认：任务挂起等待人工输入，严禁标记 succeeded。
            interrupt = latest_context.get("pending_interrupt") or {}
            phase = str(
                (interrupt.get("node") if isinstance(interrupt, dict) else None)
                or (session.phase if session is not None else "waiting")
            )
            return TaskDeferred(phase=phase, wait_reason="WAITING_INPUT")
        if state.get("status") == "failed" or (session is not None and session.status == "failed"):
            error = state.get("error") or {}
            last_error = latest_context.get("last_error") if isinstance(latest_context, dict) else None
            code = str(
                error.get("code")
                or (last_error.get("code") if isinstance(last_error, dict) else None)
                or task.error_code
                or "ANALYSIS_FAILED"
            )
            message = str(
                error.get("message")
                or (last_error.get("message") if isinstance(last_error, dict) else None)
                or task.error_message
                or "作品分析失败"
            )
            if code in PERMANENT_ERROR_CODES:
                raise TaskPermanentError(code, message)
            raise TaskRetryableError(code, message)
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
