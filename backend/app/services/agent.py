"""智能体会话服务：会话、消息、工具记录、人工确认与中断恢复（P3-28，接口规范 4.1~4.10）。

会话状态机与具体智能体执行由 ``AgentExecutor`` 注入（``app.agent.runtime.AgentRuntime``）。
本模块负责权限、状态校验、幂等与确认参数校验，并将会话与消息持久化。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from app.core.errors import ApiError
from app.core.permissions import require_inheritor, require_owner
from app.schemas.agent import (
    AGENT_STATUSES,
    SESSION_TYPES,
    AgentConfirmRequest,
    AgentMessageCreateRequest,
    AgentSessionCreateRequest,
)
from app.schemas.publish import PLATFORMS
from app.schemas.works import CRAFT_SUB_TYPES
from app.services.evidence import build_evidence, knowledge_evidence_from_suggestions
from app.services.works import WorkImageRecord, WorkRecord, format_time
from app.services.ws_events import iso_time

CONFIRMATION_TYPES = ("pricing", "copywriting", "publish")
PRICING_MONEY_LIMIT = Decimal("99999999.99")
PRICING_RATE_LIMIT = Decimal("999999.99")
PRICING_HOURS_LIMIT = Decimal("100000")
_PRICE_PATTERN = re.compile(r"(?:材料成本|材料费)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)")
_HOURS_PATTERN = re.compile(r"(?:制作工时|工时)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)")
_RATE_PATTERN = re.compile(r"(?:小时费率|费率)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)")
# 会话处于这些阶段时在等用户输入，不属于后台生成中，允许软删除。
_IDLE_WAITING_PHASES = frozenset({"waiting_craft_confirmation", "waiting_pricing_inputs", "confirming", "reviewing"})


@dataclass
class AgentSessionRecord:
    id: int
    user_id: int
    work_id: int | None
    session_type: str
    status: str = "active"
    phase: str = "queued"
    resumable_phase: str | None = None
    context: dict[str, Any] = field(default_factory=dict)
    current_step: str | None = None
    progress: float = 0.0
    last_message_preview: str | None = None
    prompt_version: str | None = None
    total_tokens: int = 0
    total_latency: float = 0.0
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class AgentMessageRecord:
    id: int
    session_id: int
    sender: str
    content: str
    content_type: str = "text"
    sequence: int = 1
    created_at: datetime | None = None


@dataclass
class AgentToolCallRecord:
    id: int
    session_id: int
    tool_name: str
    tool_input: dict[str, Any] | None = None
    tool_output: dict[str, Any] | None = None
    status: str = "success"
    error_message: str | None = None
    latency: float = 0.0
    tokens_used: int = 0
    estimated_cost: float = 0.0
    created_at: datetime | None = None


@dataclass
class AgentConfirmationRecord:
    id: int
    session_id: int
    confirmation_type: str
    action: str
    modifications: dict[str, Any] | None
    needs_copywriting: bool | None
    confirmed_by: int
    confirmed_at: datetime
    content_hash: str | None = None


@dataclass
class WorkAnalysisRecord:
    id: int
    work_id: int
    task_id: int | None
    analysis_version: str
    craft_type_pred: str
    craft_confidence: float
    sub_type_pred: str | None
    sub_confidence: float | None
    style_tags: list[dict[str, Any]] = field(default_factory=list)
    style_vector: list[float] | None = None
    style_embedding_model: str | None = None
    style_embedding_version: str | None = None
    style_description: str | None = None
    visible_details: list[str] = field(default_factory=list)
    complexity_score: float | None = None
    quality_score: float | None = None
    grad_cam_urls: list[str] = field(default_factory=list)
    vl_review: dict[str, Any] | None = None
    suggestions: list[dict[str, Any]] = field(default_factory=list)
    market_analysis: dict[str, Any] | None = None
    generated_copy: dict[str, Any] | None = None
    model_version: str = "analysis-v1"
    inference_time: float = 0.0
    token_usage: int = 0
    created_at: datetime | None = None


def _format_model_version(value: str) -> dict[str, str]:
    parts = [item.strip() for item in value.split(";") if item.strip()]
    result = {"image": "unknown", "vl": "unknown", "text": "unknown"}
    for index, key in enumerate(("image", "vl", "text")):
        if index < len(parts) and parts[index]:
            result[key] = parts[index]
    return result


def _derive_chat_title(text: str, max_chars: int = 16) -> str:
    compact = " ".join(str(text or "").split()).strip("，,。．.？?！!、：:;； ")
    prefixes = (
        "请问一下",
        "麻烦帮我",
        "请帮我介绍",
        "请帮我",
        "帮我介绍",
        "介绍一下",
        "我想了解一下",
        "我想了解",
        "请问",
        "您好",
        "你好",
        "帮我",
        "请介绍",
        "给我讲讲",
        "介绍",
    )
    for _ in range(3):
        stripped_once = False
        for prefix in prefixes:
            if compact.startswith(prefix) and len(compact) > len(prefix) + 1:
                compact = compact[len(prefix) :].lstrip("，,。:： ")
                stripped_once = True
                break
        if not stripped_once:
            break
    if not compact:
        compact = " ".join(str(text or "").split()) or "新对话"
    if len(compact) <= max_chars:
        return compact
    return compact[:max_chars].rstrip("，,。、 ") + "…"


def serialize_session(record: AgentSessionRecord) -> dict[str, Any]:
    raw_title = record.context.get("session_title") if isinstance(record.context, dict) else None
    return {
        "session_id": record.id,
        "title": raw_title if isinstance(raw_title, str) and raw_title else None,
        "session_type": record.session_type,
        "work_id": record.work_id,
        "status": record.status,
        "phase": record.phase,
        "resumable_phase": record.resumable_phase,
        "current_step": record.current_step,
        "progress": round(float(record.progress or 0.0), 4),
        "last_message_preview": record.last_message_preview,
        "total_tokens": int(record.total_tokens or 0),
        "total_latency": round(float(record.total_latency or 0.0), 3),
        "created_at": format_time(record.created_at),
        "updated_at": format_time(record.updated_at),
    }


def serialize_message(record: AgentMessageRecord) -> dict[str, Any]:
    return {
        "message_id": record.id,
        "session_id": record.session_id,
        "sender": record.sender,
        "content": record.content,
        "content_type": record.content_type,
        "sequence": record.sequence,
        "created_at": format_time(record.created_at),
    }


def serialize_tool_call(record: AgentToolCallRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "session_id": record.session_id,
        "tool_name": record.tool_name,
        "tool_input": record.tool_input,
        "tool_output": record.tool_output,
        "status": record.status,
        "error_message": record.error_message,
        "latency": round(float(record.latency or 0.0), 3),
        "tokens_used": int(record.tokens_used or 0),
        "created_at": format_time(record.created_at),
    }


def serialize_work_analysis(
    record: WorkAnalysisRecord,
    url_signer: Any | None = None,
) -> dict[str, Any]:
    grad_cam_urls = list(record.grad_cam_urls)
    if url_signer is not None:
        grad_cam_urls = [url_signer(url) or url for url in grad_cam_urls]
    model_version = _format_model_version(record.model_version)
    return {
        "work_id": record.work_id,
        "task_id": record.task_id,
        "craft_type_pred": record.craft_type_pred,
        "craft_confidence": float(record.craft_confidence),
        "sub_type_pred": record.sub_type_pred,
        "sub_confidence": float(record.sub_confidence) if record.sub_confidence is not None else None,
        "style_tags": list(record.style_tags),
        "complexity_score": float(record.complexity_score) if record.complexity_score is not None else None,
        "quality_score": float(record.quality_score) if record.quality_score is not None else None,
        "grad_cam_urls": grad_cam_urls,
        "vl_review": record.vl_review,
        "suggestions": list(record.suggestions),
        "model_version": model_version,
        "inference_time": float(record.inference_time),
        "created_at": format_time(record.created_at),
        "evidence": build_evidence(
            image={
                "grad_cam_urls": grad_cam_urls,
                "vl_review": record.vl_review,
                "visible_details": list(record.visible_details),
                "model_version": model_version,
            },
            knowledge=knowledge_evidence_from_suggestions(record.suggestions),
            rule={
                "complexity_score": float(record.complexity_score) if record.complexity_score is not None else None,
                "quality_score": float(record.quality_score) if record.quality_score is not None else None,
                "style_tags": list(record.style_tags),
                "style_vector_ref": f"work_analysis:{record.id}" if record.style_vector else None,
            },
        ),
    }


class AgentStore(Protocol):
    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None: ...

    async def get_work(self, work_id: int) -> WorkRecord | None: ...

    async def images_for_work(self, work_id: int) -> list[WorkImageRecord]: ...

    async def transition_work_status(
        self, *, work_id: int, expected_status: str, new_status: str, fields: dict[str, Any] | None = None
    ) -> WorkRecord: ...

    async def list_works(self, query: dict[str, Any]) -> tuple[list[WorkRecord], int]: ...

    async def images_for_works(self, work_ids: list[int]) -> dict[int, list[WorkImageRecord]]: ...

    async def get_work_analysis(self, work_id: int) -> WorkAnalysisRecord | None: ...

    async def save_work_analysis(self, record: WorkAnalysisRecord) -> WorkAnalysisRecord: ...

    async def create_session(
        self,
        *,
        user_id: int,
        work_id: int | None,
        session_type: str,
        status: str,
        phase: str,
        context: dict[str, Any],
        current_step: str | None,
        prompt_version: str | None,
        now: datetime,
    ) -> AgentSessionRecord: ...

    async def get_session(self, session_id: int) -> AgentSessionRecord | None: ...

    async def update_session(
        self, session_id: int, changes: dict[str, Any], *, now: datetime
    ) -> AgentSessionRecord: ...

    async def cas_update_session(
        self,
        session_id: int,
        *,
        expected_status: str,
        expected_phase: str,
        changes: dict[str, Any],
        now: datetime,
    ) -> AgentSessionRecord | None: ...

    async def update_session_title(self, session_id: int, title: str, *, now: datetime) -> AgentSessionRecord: ...

    async def soft_delete_session(self, session_id: int, user_id: int, deleted_at_iso: str) -> bool: ...

    async def save_checkpoint(self, session_id: int, state: dict[str, Any]) -> None: ...

    async def list_sessions(self, query: dict[str, Any]) -> tuple[list[AgentSessionRecord], int]: ...

    async def add_message(
        self, *, session_id: int, sender: str, content: str, content_type: str = "text", now: datetime
    ) -> AgentMessageRecord: ...

    async def list_messages(
        self, *, session_id: int, after_sequence: int, page: int, page_size: int
    ) -> tuple[list[AgentMessageRecord], int]: ...

    async def add_tool_call(
        self,
        *,
        session_id: int,
        tool_name: str,
        tool_input: dict[str, Any] | None,
        tool_output: dict[str, Any] | None,
        status: str,
        error_message: str | None,
        latency: float,
        tokens_used: int,
        estimated_cost: float,
        now: datetime,
    ) -> AgentToolCallRecord: ...

    async def list_tool_calls(
        self, *, session_id: int, tool_name: str | None, status: str | None, page: int, page_size: int
    ) -> tuple[list[AgentToolCallRecord], int]: ...

    async def add_confirmation(
        self,
        *,
        session_id: int,
        confirmation_type: str,
        action: str,
        modifications: dict[str, Any] | None,
        needs_copywriting: bool | None,
        confirmed_by: int,
        confirmed_at: datetime,
        content_hash: str | None,
    ) -> AgentConfirmationRecord: ...

    async def has_confirmation(self, session_id: int, confirmation_type: str, action: str) -> bool: ...


class AgentExecutor(Protocol):
    async def run(self, session_id: int, *, input_data: dict[str, Any] | None = None) -> None: ...

    async def resume(self, session_id: int, human_input: dict[str, Any] | None) -> dict[str, Any] | None: ...


class ProgressPublisher(Protocol):
    async def progress(self, **kwargs: Any) -> dict[str, Any]: ...


def parse_pricing_inputs(text: str) -> dict[str, Any]:
    """解析传承人提交的材料成本、制作工时与可选小时费率（JSON 或中文键值文本）。"""

    raw: dict[str, Any] = {}
    try:
        loaded = json.loads(text)
        if isinstance(loaded, dict):
            raw = loaded
    except ValueError:
        raw = {}
    if not raw:
        price_match = _PRICE_PATTERN.search(text)
        hours_match = _HOURS_PATTERN.search(text)
        rate_match = _RATE_PATTERN.search(text)
        if price_match:
            raw["material_cost"] = price_match.group(1)
        if hours_match:
            raw["hours_spent"] = hours_match.group(1)
        if rate_match:
            raw["hourly_rate"] = rate_match.group(1)
    if raw.get("material_cost") is None or raw.get("hours_spent") is None:
        raise ApiError(400, 40001, "请提供材料成本与制作工时，可附带小时费率")
    unknown = set(raw) - {"material_cost", "hours_spent", "hourly_rate"}
    if unknown:
        raise ApiError(400, 40001, "定价输入包含不支持的字段")

    def parse_decimal(value: Any, label: str, maximum: Decimal) -> str:
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ApiError(400, 40001, f"{label}必须为数字") from exc
        if not number.is_finite() or number < 0 or number > maximum:
            raise ApiError(400, 40001, f"{label}超出允许范围")
        exponent = number.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ApiError(400, 40001, f"{label}最多保留两位小数")
        return format(number.quantize(Decimal("0.01")), "f")

    result: dict[str, Any] = {
        "material_cost": parse_decimal(raw["material_cost"], "材料成本", PRICING_MONEY_LIMIT),
        "hours_spent": parse_decimal(raw["hours_spent"], "制作工时", PRICING_HOURS_LIMIT),
    }
    if raw.get("hourly_rate") is not None:
        result["hourly_rate"] = parse_decimal(raw["hourly_rate"], "小时费率", PRICING_RATE_LIMIT)
    return result


def parse_craft_confirmation(text: str) -> dict[str, str | None]:
    raw: dict[str, Any] = {}
    try:
        loaded = json.loads(text)
        if isinstance(loaded, dict):
            raw = loaded
    except ValueError:
        raw = {}
    if not raw:
        for code in CRAFT_SUB_TYPES:
            if code in text:
                raw["craft_type"] = code
        for craft, subtypes in CRAFT_SUB_TYPES.items():
            for code in subtypes:
                if code in text:
                    raw["sub_type"] = code
                    raw.setdefault("craft_type", craft)
    craft_type = raw.get("craft_type")
    if craft_type not in CRAFT_SUB_TYPES:
        raise ApiError(400, 40001, "请提供有效的工艺类型编码")
    sub_type = raw.get("sub_type")
    if sub_type is not None and sub_type not in CRAFT_SUB_TYPES[craft_type]:
        raise ApiError(400, 40001, "子类编码不属于当前工艺")
    unknown = set(raw) - {"craft_type", "sub_type"}
    if unknown:
        raise ApiError(400, 40001, "工艺确认包含不支持的字段")
    return {"craft_type": craft_type, "sub_type": sub_type}


class AgentService:
    def __init__(
        self,
        store: AgentStore,
        executor: AgentExecutor,
        *,
        publisher: ProgressPublisher | None = None,
        clock: Callable[[], datetime] | None = None,
        background: bool = True,
        quota: Any | None = None,
        task_store: Any | None = None,
    ) -> None:
        self._store = store
        self._executor = executor
        self._publisher = publisher
        self._clock = clock or (lambda: datetime.now(UTC))
        self._background = background
        self._quota = quota
        self._task_store = task_store
        self._tasks: set[asyncio.Task[Any]] = set()
        self._session_tasks: dict[int, asyncio.Task[Any]] = {}

    # ------------------------------------------------------------------ 任务调度与配额
    def _schedule_for(self, session_id: int, coro: Awaitable[None]) -> None:
        self._scheduling_session = session_id
        try:
            self._schedule(coro)
        finally:
            self._scheduling_session = None

    def _schedule(self, coro: Awaitable[None]) -> None:
        session_id = getattr(self, "_scheduling_session", None)
        if self._background:
            task = asyncio.get_running_loop().create_task(coro)
            self._tasks.add(task)
            if session_id is not None:
                self._session_tasks[session_id] = task

            def _cleanup(done: asyncio.Task[Any], sid: int | None = session_id) -> None:
                self._tasks.discard(done)
                if sid is not None and self._session_tasks.get(sid) is done:
                    self._session_tasks.pop(sid, None)

            task.add_done_callback(_cleanup)
        else:
            try:
                asyncio.get_running_loop().create_task(coro)
            except RuntimeError:
                asyncio.run(coro)

    async def _reserve_quota(self, user_id: int) -> Any:
        if self._quota is None:
            return None
        reserve = getattr(self._quota, "reserve", None)
        if callable(reserve):
            return await reserve(user_id)
        await self._quota.check(user_id)
        return ("legacy", user_id)

    async def _commit_quota(self, token: Any) -> None:
        if token is None or self._quota is None:
            return
        if isinstance(token, tuple) and token and token[0] == "legacy":
            await self._quota.record(token[1])
            return
        commit = getattr(self._quota, "commit", None)
        if callable(commit):
            await commit(token)

    async def _release_quota(self, token: Any) -> None:
        if token is None or self._quota is None or (isinstance(token, tuple) and token and token[0] == "legacy"):
            return
        release = getattr(self._quota, "release", None)
        if callable(release):
            await release(token)

    async def drain(self) -> None:
        """等待所有后台会话任务结束（测试与优雅关闭使用）。"""

        while self._tasks:
            tasks = list(self._tasks)
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _rollback_analysis_work(self, session_id: int) -> None:
        try:
            session = await self._store.get_session(session_id)
            if session is None or session.session_type != "analysis" or session.work_id is None:
                return
            target = str((session.context or {}).get("previous_work_status") or "draft")
            if target not in {"draft", "analyzed"}:
                target = "draft"
            work = await self._store.get_work(session.work_id)
            if work is not None and work.status == "analyzing":
                await self._store.transition_work_status(
                    work_id=session.work_id, expected_status="analyzing", new_status=target
                )
        except Exception:  # noqa: BLE001 - 回滚失败不覆盖原始异常
            return

    async def _finalize_waiting_task(
        self, session_id: int, *, succeeded: bool, error_code: str | None = None, error_message: str | None = None
    ) -> None:
        if self._task_store is None:
            return
        try:
            session = await self._store.get_session(session_id)
            task_id = ((session.context if session else None) or {}).get("task_id")
            finalize = getattr(self._task_store, "finalize_resumed_task", None)
            if not isinstance(task_id, int) or not callable(finalize):
                return
            await finalize(
                task_id, self._clock(), succeeded=succeeded, error_code=error_code, error_message=error_message
            )
        except Exception:  # noqa: BLE001 - 任务收尾失败不覆盖原始异常
            return

    # ------------------------------------------------------------------ 权限与校验
    async def _require_certified(self, principal: Any) -> tuple[int, bool]:
        require_inheritor(principal)
        profile = await self._store.get_inheritor_profile(principal.user.id)
        if profile is None or not profile[1]:
            raise ApiError(403, 40302, "传承人认证状态不满足要求")
        return profile

    @staticmethod
    def _is_soft_deleted(session: AgentSessionRecord) -> bool:
        return bool((session.context or {}).get("deleted_at"))

    async def _load_session(self, principal: Any, session_id: int, *, allow_admin: bool = True) -> AgentSessionRecord:
        session = await self._store.get_session(session_id)
        if session is None or self._is_soft_deleted(session):
            raise ApiError(404, 40401, "资源不存在")
        is_owner = session.user_id == principal.user.id
        is_admin = allow_admin and principal.user.role == "admin"
        if not is_owner and not is_admin:
            raise ApiError(403, 40303, "不是资源所有者或参与者")
        return session

    async def get_session(self, principal: Any, session_id: int) -> dict[str, Any]:
        return serialize_session(await self._load_session(principal, session_id))

    async def delete_session(self, principal: Any, session_id: int) -> dict[str, Any]:
        session = await self._store.get_session(session_id)
        # 对不存在与不属于本人的会话统一返回 404，避免泄露他人会话是否存在。
        if session is None or session.user_id != principal.user.id:
            raise ApiError(404, 40401, "资源不存在")
        if self._is_soft_deleted(session):
            return {"session_id": session.id, "deleted": True}
        busy = (
            session.status == "active"
            and session.phase not in _IDLE_WAITING_PHASES
            and session.phase not in {"completed", "failed"}
        )
        if busy:
            raise ApiError(409, 40903, "会话正在生成回复，请稍后再删除")
        now = self._clock()
        deleted = await self._store.soft_delete_session(session.id, principal.user.id, iso_time(now))
        if not deleted:
            latest = await self._store.get_session(session.id)
            if latest is None or latest.user_id != principal.user.id:
                raise ApiError(404, 40401, "资源不存在")
            if not self._is_soft_deleted(latest):
                raise ApiError(409, 40903, "会话状态已变化，请刷新后重试")
        return {"session_id": session.id, "deleted": True}

    async def update_session_title(self, principal: Any, session_id: int, title: str) -> dict[str, Any]:
        session = await self._load_session(principal, session_id, allow_admin=False)
        cleaned = " ".join(str(title or "").split()).strip()
        if not cleaned:
            raise ApiError(400, 40001, "会话标题不能为空")
        cleaned = cleaned[:60]
        updated = await self._store.update_session_title(session.id, cleaned, now=self._clock())
        return serialize_session(updated)

    # ------------------------------------------------------------------ 创建会话
    async def create_session(self, principal: Any, payload: AgentSessionCreateRequest) -> dict[str, Any]:
        now = self._clock()
        session_type = payload.session_type
        if session_type == "analysis":
            # 分析会话必须经 /works/{id}/analysis 正规入口（建任务+置 analyzing+并发配额）。
            raise ApiError(400, 40001, "analysis 会话请通过 /works/{id}/analysis 提交分析任务")
        work: WorkRecord | None = None
        context_init: dict[str, Any] = {"role": principal.user.role}
        if session_type in {"market_match", "copywriting"}:
            _, certified = await self._require_certified(principal)
            context_init["is_certified"] = certified
            assert payload.work_id is not None
            work = await self._store.get_work(payload.work_id)
            if work is None or work.deleted_at is not None:
                raise ApiError(404, 40401, "资源不存在")
            require_owner(principal, work.inheritor_user_id)
            allowed = {
                "analysis": {"draft", "analyzed"},
                "market_match": {"analyzed"},
                "copywriting": {"matched"},
            }[session_type]
            if work.status not in allowed:
                raise ApiError(409, 40903, "作品当前状态不允许创建该类型会话")
        elif payload.work_id is not None:
            work = await self._store.get_work(payload.work_id)
            if work is None or work.deleted_at is not None:
                raise ApiError(404, 40401, "资源不存在")
            require_owner(principal, work.inheritor_user_id)

        quota_token = await self._reserve_quota(principal.user.id)
        try:
            from app.agent.prompt_registry import get_prompt

            prompt_version = get_prompt(session_type).prompt_version
            if session_type == "chat" and payload.message:
                context_init["session_title"] = _derive_chat_title(payload.message)
            session = await self._store.create_session(
                user_id=principal.user.id,
                work_id=work.id if work else None,
                session_type=session_type,
                status="active",
                phase="queued",
                context=context_init,
                current_step="排队中",
                prompt_version=prompt_version,
                now=now,
            )
            if payload.message is not None:
                await self._store.add_message(
                    session_id=session.id, sender="user", content=payload.message, content_type="text", now=now
                )
                session = await self._store.update_session(
                    session.id, {"last_message_preview": payload.message[:100]}, now=now
                )
            await self._publish_progress(session, status="active", phase="queued", current_step="排队中", progress=0.0)
            await self._commit_quota(quota_token)
        except Exception:
            await self._release_quota(quota_token)
            raise
        self._schedule_for(session.id, self._run_safe(session.id, {"message": payload.message}))
        return serialize_session(session)

    async def start_copywriting_session(
        self, principal: Any, *, work_id: int, versions: list[str], instructions: str | None
    ) -> dict[str, Any]:
        """供发布模块 7.2 生成文案使用：受理后进入 copywriting 会话。"""

        await self._require_certified(principal)
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        if work.status != "matched":
            raise ApiError(409, 40903, "作品当前状态不允许生成文案")
        quota_token = await self._reserve_quota(principal.user.id)
        try:
            from app.agent.prompt_registry import get_prompt

            now = self._clock()
            session = await self._store.create_session(
                user_id=principal.user.id,
                work_id=work.id,
                session_type="copywriting",
                status="active",
                phase="copywriting",
                context={
                    "role": "inheritor",
                    "is_certified": True,
                    "requested_versions": list(versions),
                    "instructions": instructions,
                },
                current_step="准备生成文案",
                prompt_version=get_prompt("copywriting").prompt_version,
                now=now,
            )
            await self._publish_progress(
                session, status="active", phase="copywriting", current_step="准备生成文案", progress=0.05
            )
            await self._commit_quota(quota_token)
        except Exception:
            await self._release_quota(quota_token)
            raise
        self._schedule_for(
            session.id, self._run_safe(session.id, {"versions": list(versions), "instructions": instructions})
        )
        return serialize_session(session)

    async def _run_safe(self, session_id: int, input_data: dict[str, Any] | None) -> None:
        try:
            await self._executor.run(session_id, input_data=input_data)
        except Exception as exc:  # noqa: BLE001 - 执行器异常兜底为会话失败，避免后台任务静默消失
            now = self._clock()
            session = await self._store.get_session(session_id)
            if session is not None and session.status not in {"completed", "failed"}:
                await self._store.update_session(
                    session_id,
                    {"status": "failed", "phase": "failed", "current_step": "执行失败", "total_latency": 0.0},
                    now=now,
                )
            await self._rollback_analysis_work(session_id)
            await self._finalize_waiting_task(
                session_id, succeeded=False, error_code=type(exc).__name__, error_message=str(exc)[:500]
            )
            raise exc

    async def _publish_progress(
        self, session: AgentSessionRecord, *, status: str, phase: str, current_step: str, progress: float
    ) -> None:
        if self._publisher is None:
            return
        task_id = session.context.get("task_id") if isinstance(session.context, dict) else None
        try:
            await self._publisher.progress(
                session_id=session.id,
                task_id=task_id if isinstance(task_id, int) else None,
                status=status,
                phase=phase,
                current_step=current_step,
                progress=progress,
            )
        except Exception:  # noqa: BLE001 - 进度推送失败不影响主流程
            return

    # ------------------------------------------------------------------ 会话列表与历史
    async def list_sessions(
        self,
        principal: Any,
        *,
        session_type: str | None = None,
        status: str | None = None,
        work_id: int | None = None,
        user_id: int | None = None,
        sort: str = "updated_at_desc",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        if session_type is not None and session_type not in SESSION_TYPES:
            raise ApiError(400, 40001, "会话类型不合法")
        if status is not None and status not in AGENT_STATUSES:
            raise ApiError(400, 40001, "会话状态不合法")
        if sort not in {"updated_at_desc", "created_at_desc", "created_at_asc"}:
            raise ApiError(400, 40001, "排序参数不合法")
        owner_user_id = principal.user.id
        if user_id is not None:
            if principal.user.role != "admin":
                raise ApiError(403, 40301, "仅管理员可按用户筛选")
            owner_user_id = user_id
        if work_id is not None:
            work = await self._store.get_work(work_id)
            if work is None or work.deleted_at is not None:
                raise ApiError(404, 40401, "资源不存在")
            if principal.user.role != "admin" and work.inheritor_user_id != principal.user.id:
                raise ApiError(403, 40303, "不是资源所有者或参与者")
        items, total = await self._store.list_sessions(
            {
                "user_id": owner_user_id,
                "session_type": session_type,
                "status": status,
                "work_id": work_id,
                "sort": sort,
                "page": page,
                "page_size": page_size,
            }
        )
        return self._page([serialize_session(item) for item in items], total, page, page_size)

    async def list_messages(
        self,
        principal: Any,
        session_id: int,
        *,
        after_sequence: int = 0,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        await self._load_session(principal, session_id)
        if after_sequence < 0:
            raise ApiError(400, 40001, "after_sequence 不能为负数")
        items, total = await self._store.list_messages(
            session_id=session_id, after_sequence=after_sequence, page=page, page_size=page_size
        )
        return self._page([serialize_message(item) for item in items], total, page, page_size)

    async def list_tool_calls(
        self,
        principal: Any,
        session_id: int,
        *,
        tool_name: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        await self._load_session(principal, session_id)
        if tool_name is not None and not 1 <= len(tool_name) <= 100:
            raise ApiError(400, 40001, "工具名称长度须为 1~100 字符")
        if status is not None and status not in {"success", "error", "timeout"}:
            raise ApiError(400, 40001, "工具调用状态不合法")
        items, total = await self._store.list_tool_calls(
            session_id=session_id, tool_name=tool_name, status=status, page=page, page_size=page_size
        )
        return self._page([serialize_tool_call(item) for item in items], total, page, page_size)

    # ------------------------------------------------------------------ 发送消息
    async def send_message(self, principal: Any, session_id: int, payload: AgentMessageCreateRequest) -> dict[str, Any]:
        session = await self._load_session(principal, session_id, allow_admin=False)
        # 通用对话无多阶段状态机，上一轮完成后允许在同一会话继续追问；其它会话仍须处于 active。
        can_continue_chat = session.session_type == "chat" and session.status == "completed"
        if session.status != "active" and not can_continue_chat:
            raise ApiError(409, 40903, "仅 active 会话可发送消息")
        if payload.expected_phase is not None and payload.expected_phase != session.phase:
            raise ApiError(409, 40903, "会话阶段已变化，请刷新后重试")

        # 所有阶段/参数校验必须在写入消息之前完成，失败请求不得在聊天历史留下脏消息。
        parsed_pricing: dict[str, Any] | None = None
        parsed_craft: dict[str, Any] | None = None
        followup_kind: str | None = None
        if session.session_type == "chat":
            followup_kind = "chat"
        elif session.phase == "waiting_pricing_inputs":
            parsed_pricing = parse_pricing_inputs(payload.message)
            followup_kind = "pricing_inputs"
        elif session.phase == "waiting_craft_confirmation":
            parsed_craft = parse_craft_confirmation(payload.message)
            followup_kind = "craft_confirmation"
        else:
            raise ApiError(409, 40903, "当前会话阶段不支持发送自由消息")

        now = self._clock()
        message = await self._store.add_message(
            session_id=session.id, sender="user", content=payload.message, content_type="text", now=now
        )
        updates: dict[str, Any] = {"last_message_preview": payload.message[:100]}
        context = dict(session.context or {})
        if followup_kind == "chat":
            updates.update({"phase": "generating", "current_step": "生成回复"})
            if session.status == "completed":
                # 重新激活会话；消息历史保留在同一 session_id 下，供下一次模型调用读取上下文。
                updates.update({"status": "active", "progress": 0.0})
            updated = await self._store.update_session(session.id, updates, now=now)
            self._schedule_for(session.id, self._run_safe(session.id, {"message": payload.message}))
            return {"message": serialize_message(message), "session": serialize_session(updated)}
        if followup_kind == "pricing_inputs":
            assert parsed_pricing is not None
            context["pricing_inputs"] = parsed_pricing
            updates.update(
                {
                    "context": context,
                    "phase": "pricing",
                    "current_step": "计算定价建议",
                    "progress": 0.55,
                }
            )
            updated = await self._store.update_session(session.id, updates, now=now)
            self._schedule_for(
                session.id,
                self._resume_safe(session.id, {"action": "submit_pricing_inputs", "pricing_inputs": parsed_pricing}),
            )
            return {"message": serialize_message(message), "session": serialize_session(updated)}
        assert parsed_craft is not None
        context["confirmed_craft"] = parsed_craft
        updates.update(
            {
                "context": context,
                "phase": "searching",
                "current_step": "检索知识库",
                "progress": 0.55,
            }
        )
        updated = await self._store.update_session(session.id, updates, now=now)
        self._schedule_for(session.id, self._resume_safe(session.id, {"action": "confirm_craft", **parsed_craft}))
        return {"message": serialize_message(message), "session": serialize_session(updated)}

    async def _resume_safe(self, session_id: int, human_input: dict[str, Any] | None) -> None:
        try:
            if human_input is None:
                await self._executor.run(session_id, input_data=None)
            else:
                await self._executor.resume(session_id, human_input)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            now = self._clock()
            session = await self._store.get_session(session_id)
            if session is not None and session.status not in {"completed", "failed"}:
                await self._store.update_session(
                    session_id, {"status": "failed", "phase": "failed", "current_step": "执行失败"}, now=now
                )
            await self._rollback_analysis_work(session_id)
            await self._finalize_waiting_task(
                session_id, succeeded=False, error_code=type(exc).__name__, error_message=str(exc)[:500]
            )
            raise exc

    # ------------------------------------------------------------------ 人工确认
    @staticmethod
    def _decimal_field(value: Any, label: str, maximum: Decimal) -> str:
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ApiError(400, 40001, f"{label}必须为十进制数值")
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ApiError(400, 40001, f"{label}必须为十进制数值") from exc
        if not number.is_finite() or number < 0 or number > maximum:
            raise ApiError(400, 40001, f"{label}超出允许范围")
        exponent = number.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ApiError(400, 40001, f"{label}最多保留两位小数")
        return format(number.quantize(Decimal("0.01")), "f")

    def _validate_modifications(
        self, confirmation_type: str, modifications: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        if modifications is None:
            return None
        if confirmation_type == "pricing":
            allowed = {"material_cost", "hours_spent", "hourly_rate"}
            unknown = set(modifications) - allowed
            if unknown or "material_cost" not in modifications or "hours_spent" not in modifications:
                raise ApiError(400, 40001, "定价修改仅支持 material_cost、hours_spent 与可选 hourly_rate")
            result: dict[str, Any] = {
                "material_cost": self._decimal_field(modifications["material_cost"], "材料成本", PRICING_MONEY_LIMIT),
                "hours_spent": self._decimal_field(modifications["hours_spent"], "工时", PRICING_HOURS_LIMIT),
            }
            if modifications.get("hourly_rate") is not None:
                result["hourly_rate"] = self._decimal_field(
                    modifications["hourly_rate"], "小时费率", PRICING_RATE_LIMIT
                )
            return result
        if confirmation_type == "copywriting":
            if set(modifications) - {"draft_id", "title", "content"} or set(modifications) != {
                "draft_id",
                "title",
                "content",
            }:
                raise ApiError(400, 40001, "文案修改必须且只能包含 draft_id、title 与 content")
            draft_id = modifications["draft_id"]
            title = modifications["title"]
            content = modifications["content"]
            if isinstance(draft_id, bool) or not isinstance(draft_id, int) or draft_id < 1:
                raise ApiError(400, 40001, "draft_id 必须为正整数")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
                raise ApiError(400, 40001, "标题长度须为 1~200 字符")
            if not isinstance(content, str) or not 1 <= len(content.strip()) <= 20000:
                raise ApiError(400, 40001, "文案正文长度须为 1~20000 字符")
            return {"draft_id": draft_id, "title": title.strip(), "content": content.strip()}
        if confirmation_type == "publish":
            if set(modifications) - {"draft_id", "content", "platform"} or not {
                "draft_id",
                "content",
                "platform",
            }.issubset(modifications):
                raise ApiError(400, 40001, "发布修改必须包含 draft_id、content 与 platform")
            draft_id = modifications["draft_id"]
            content = modifications["content"]
            platform = modifications["platform"]
            if isinstance(draft_id, bool) or not isinstance(draft_id, int) or draft_id < 1:
                raise ApiError(400, 40001, "draft_id 必须为正整数")
            if not isinstance(content, str) or not 1 <= len(content.strip()) <= 20000:
                raise ApiError(400, 40001, "文案正文长度须为 1~20000 字符")
            if platform not in PLATFORMS:
                raise ApiError(400, 40001, "发布平台不合法")
            return {"draft_id": draft_id, "content": content.strip(), "platform": platform}
        raise ApiError(400, 40001, "确认类型不合法")

    async def _transition_session(
        self,
        session_id: int,
        *,
        expected_status: str,
        expected_phase: str,
        changes: dict[str, Any],
        now: datetime,
    ) -> AgentSessionRecord | None:
        cas = getattr(self._store, "cas_update_session", None)
        if callable(cas):
            return await cas(
                session_id,
                expected_status=expected_status,
                expected_phase=expected_phase,
                changes=changes,
                now=now,
            )
        current = await self._store.get_session(session_id)
        if current is None or current.status != expected_status or current.phase != expected_phase:
            return None
        return await self._store.update_session(session_id, changes, now=now)

    async def confirm(self, principal: Any, session_id: int, payload: AgentConfirmRequest) -> dict[str, Any]:
        session = await self._load_session(principal, session_id, allow_admin=False)
        if session.status != "active":
            raise ApiError(409, 40903, "会话不在可确认状态")
        if session.phase not in {"confirming", "reviewing"}:
            raise ApiError(409, 40903, "当前没有待确认事项")
        if payload.expected_phase != session.phase:
            raise ApiError(409, 40903, "确认阶段已变化，请刷新后重试")
        confirmation_type = (session.context or {}).get("confirmation_type")
        if confirmation_type not in CONFIRMATION_TYPES:
            raise ApiError(409, 40903, "当前没有待确认事项")
        modifications = self._validate_modifications(confirmation_type, payload.modifications)
        if confirmation_type == "pricing" and payload.action == "approve":
            if payload.needs_copywriting is None:
                raise ApiError(400, 40001, "定价确认通过时必须明确 needs_copywriting")
        elif payload.needs_copywriting is not None:
            raise ApiError(400, 40001, "仅定价确认通过时可提供 needs_copywriting")
        now = self._clock()
        original_phase = session.phase
        processing_phase = f"{original_phase}_processing"
        # 原子状态迁移：并发/重复 confirm 只允许一个请求推进状态机，避免重复工具副作用。
        claimed = await self._transition_session(
            session.id,
            expected_status="active",
            expected_phase=original_phase,
            changes={"phase": processing_phase, "current_step": "处理人工确认"},
            now=now,
        )
        if claimed is None:
            raise ApiError(409, 40903, "确认已处理或会话阶段已变化，请刷新后重试")
        human_input = {
            "action": payload.action,
            "modifications": modifications,
            "needs_copywriting": payload.needs_copywriting,
            "confirmed_by": principal.user.id,
            "confirmed_at": iso_time(now),
        }
        try:
            result = await self._executor.resume(session_id, human_input)
        except Exception:
            latest = await self._store.get_session(session_id)
            if latest is not None and latest.phase == processing_phase and latest.status == "active":
                await self._store.update_session(
                    session.id,
                    {"phase": original_phase, "current_step": "等待确认"},
                    now=self._clock(),
                )
            raise
        if result is None:
            latest = await self._store.get_session(session_id)
            if latest is not None and latest.phase == processing_phase and latest.status == "active":
                await self._store.update_session(
                    session.id, {"phase": original_phase, "current_step": "等待确认"}, now=self._clock()
                )
            raise ApiError(500, 50001, "确认处理失败")
        updated = await self._store.get_session(session_id)
        assert updated is not None
        return {
            "confirmation_id": result["confirmation_id"],
            "confirmed_by": principal.user.id,
            "confirmed_at": result.get("confirmed_at", iso_time(now)),
            "action": payload.action,
            "needs_copywriting": payload.needs_copywriting if confirmation_type == "pricing" else None,
            "session": serialize_session(updated),
        }

    # ------------------------------------------------------------------ 中断与恢复
    async def interrupt(self, principal: Any, session_id: int) -> dict[str, Any]:
        session = await self._load_session(principal, session_id, allow_admin=False)
        if session.status != "active":
            raise ApiError(409, 40903, "仅 active 会话可中断")
        now = self._clock()
        task = self._session_tasks.get(session.id)
        waiting_human = session.phase in {
            "waiting_craft_confirmation",
            "waiting_pricing_inputs",
            "confirming",
            "reviewing",
        }
        if task is not None and not task.done() and not waiting_human:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        updated = await self._store.update_session(
            session.id,
            {
                "status": "interrupted",
                "resumable_phase": session.phase,
                "current_step": "已中断",
            },
            now=now,
        )
        if self._publisher is not None:
            try:
                await self._publisher.progress(
                    session_id=session.id,
                    task_id=session.context.get("task_id") if isinstance(session.context, dict) else None,
                    status="interrupted",
                    phase=session.phase,
                    current_step="已中断",
                    progress=float(session.progress or 0),
                )
            except Exception:  # noqa: BLE001
                pass
        return serialize_session(updated)

    async def resume(self, principal: Any, session_id: int) -> dict[str, Any]:
        session = await self._load_session(principal, session_id, allow_admin=False)
        if session.status not in {"interrupted", "paused"}:
            raise ApiError(409, 40903, "仅 interrupted 或 paused 会话可恢复")
        phase = session.resumable_phase or session.phase
        context = dict(session.context or {})
        now = self._clock()
        pending_interrupt = context.get("pending_interrupt")
        waiting_phase = phase in {
            "waiting_craft_confirmation",
            "waiting_pricing_inputs",
            "confirming",
            "reviewing",
        }
        if isinstance(pending_interrupt, dict) or waiting_phase:
            # 中断发生在等待人工输入阶段：恢复为可继续交互的等待态，不再向确认节点硬塞 "resume" 动作。
            updated = await self._store.update_session(
                session.id,
                {
                    "status": "active",
                    "phase": phase,
                    "resumable_phase": None,
                    "current_step": "已恢复，等待用户操作",
                },
                now=now,
            )
            return serialize_session(updated)
        updated = await self._store.update_session(
            session.id,
            {
                "status": "active",
                "phase": phase,
                "resumable_phase": None,
                "current_step": "恢复执行",
            },
            now=now,
        )
        self._schedule_for(session.id, self._resume_safe(session.id, None))
        return serialize_session(updated)

    @staticmethod
    def _page(items: list[dict[str, Any]], total: int, page: int, page_size: int) -> dict[str, Any]:
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {"items": items, "total": total, "page": page, "page_size": page_size, "total_pages": total_pages}
