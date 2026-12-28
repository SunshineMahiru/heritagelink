"""智能体运行时：作品分析 / 市场匹配 / 文案生成状态图节点与真实工具/模型接入（P3-05~P3-08 / P3-26~P3-28）。

- 节点通过 ``ToolRegistry`` 调用真实工具执行器，模型与推理服务全部经网关与内部推理客户端；
- 每个节点初次执行 + 最多 2 次重试由状态图引擎负责；检查点保存于 ``agent_sessions.context.graph_state``；
- 人工确认、工艺确认与定价输入通过 ``GraphInterrupt`` 中断，``resume`` 从同一节点继续；
- 会话状态、工具调用记录（脱敏）、确认记录与作品分析结果持久化，并推送 WebSocket 事件。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.agent.graph import END, GraphInterrupt, StateGraph
from app.agent.handlers import AgentToolHandlers, LLMBudgetExceeded, LLMUnavailable
from app.agent.prompt_registry import get_prompt
from app.agent.tools import ToolContext, ToolError, ToolRegistry
from app.agent.usage import ToolUsage
from app.core.errors import ApiError
from app.schemas.market import ConfirmPricingRequest
from app.schemas.publish import PublishConfirmRequest  # noqa: F401 - 类型提示与测试引用
from app.schemas.works import CRAFT_SUB_TYPES
from app.services.agent import (
    AgentSessionRecord,
    AgentStore,
    WorkAnalysisRecord,
)
from app.services.publish import content_hash
from app.services.ws_events import WsEventPublisher, iso_time, sanitize_summary

ALL_VERSIONS = ["ecommerce", "social", "exhibition"]
CHAT_HISTORY_LIMIT = 24
CHAT_HISTORY_CHAR_BUDGET = 6000
CHAT_OBSERVATION_CHAR_LIMIT = 1800
CHAT_STEP_MAX_TOKENS = 600
CHAT_FINAL_MAX_TOKENS = 700
CHAT_WORK_KEYWORDS = ("作品", "我的", "分析", "文案", "发布", "草稿", "定价", "匹配", "收藏", "状态", "价格")
# 显式规划路由指令：按关键词意图在系统消息中注入本轮必须遵循的取证路径，
# 避免模型凭内部知识直接回答专业知识/政策问题（实测 T06 未调用检索）。
CHAT_PLAN_DIRECTIVES = {
    "knowledge": (
        "本轮问题判定为专业知识/政策查询：回答前必须先调用 search_knowledge 获取平台资料，"
        "再依据返回结果作答；若检索为空或降级，按要求说明资料不足，不得仅凭内部知识给出确定结论或编造引用。"
    ),
    "work": (
        "本轮问题判定为本人作品查询：必须先调用作品工具获取当前用户实时数据，并使用返回的真实 work_id；"
        "不得凭记忆猜测作品状态、价格或分析结果。"
    ),
    "knowledge_and_work": (
        "本轮问题同时涉及专业知识与本人作品：先调用 search_knowledge 与作品工具获取真实数据，再据实作答。"
    ),
    "general": ("本轮为一般对话：可直接回答；若回答涉及工艺技法、历史、材料、政策等事实内容，仍须先检索知识库。"),
}
CHAT_KNOWLEDGE_KEYWORDS = (
    "技法",
    "工艺",
    "历史",
    "文化",
    "材料",
    "政策",
    "非遗",
    "陶瓷",
    "刺绣",
    "青花",
    "粉彩",
    "苏绣",
    "湘绣",
    "区别",
    "特点",
    "介绍",
    "知识",
)


def _phase_error_code(code: str) -> int:
    mapping = {
        "MODEL_TIMEOUT": 50002,
        "MODEL_UNAVAILABLE": 50003,
        "INFERENCE_NOT_CONFIGURED": 50003,
        "LLM_UNAVAILABLE": 50003,
        "BUDGET_EXCEEDED": 42901,
        "INVALID_ARGUMENTS": 40001,
        "INVALID_IMAGE": 40001,
    }
    return mapping.get(code, 50001)


class _SessionCheckpointer:
    def __init__(self, store: AgentStore, session_id: int) -> None:
        self._store = store
        self._session_id = session_id

    async def save(self, session_id: str, state: dict[str, Any]) -> None:
        del session_id
        await self._store.save_checkpoint(self._session_id, state)

    async def load(self, session_id: str) -> dict[str, Any] | None:
        del session_id
        session = await self._store.get_session(self._session_id)
        if session is None:
            return None
        state = (session.context or {}).get("graph_state")
        return dict(state) if isinstance(state, dict) else None


class AgentRuntime:
    def __init__(
        self,
        store: AgentStore,
        registry: ToolRegistry,
        publisher: WsEventPublisher | None,
        *,
        publish_store: Any,
        market_service: Any,
        handlers: AgentToolHandlers | None = None,
        clock: Callable[[], datetime] | None = None,
        retry_backoff_seconds: float = 0.0,
        task_store: Any | None = None,
        preference_memory_enabled: bool = True,
    ) -> None:
        self._store = store
        self._registry = registry
        self._publisher = publisher
        self._publish_store = publish_store
        self._market = market_service
        self._tool_handlers = handlers
        self._clock = clock or (lambda: datetime.now(UTC))
        self._retry_backoff = retry_backoff_seconds
        self._task_store = task_store
        self._preference_memory_enabled = bool(preference_memory_enabled)

    # ------------------------------------------------------------------ 入口
    async def run(self, session_id: int, *, input_data: dict[str, Any] | None = None) -> dict[str, Any] | None:
        session = await self._store.get_session(session_id)
        if session is None:
            raise RuntimeError(f"会话不存在：{session_id}")
        started = time.perf_counter()
        if session.session_type == "chat":
            return await self._run_chat(session, input_data or {})
        graph = self._build_graph(session)
        state = self._initial_state(session, input_data or {})
        state = await graph.run(
            state,
            session_id=str(session.id),
            checkpointer=_SessionCheckpointer(self._store, session.id),
            retry_backoff_seconds=self._retry_backoff,
        )
        elapsed = time.perf_counter() - started
        await self._handle_result(session, state, graph, elapsed)
        return state

    async def resume(self, session_id: int, human_input: dict[str, Any] | None) -> dict[str, Any] | None:
        session = await self._store.get_session(session_id)
        if session is None:
            raise RuntimeError(f"会话不存在：{session_id}")
        if session.session_type == "chat":
            return await self._run_chat(session, {"message": (human_input or {}).get("message", "")})
        started = time.perf_counter()
        graph = self._build_graph(session)
        checkpointer = _SessionCheckpointer(self._store, session.id)
        state = await checkpointer.load(str(session.id))
        if state is not None and state.get("status") == "waiting_input":
            state = await graph.resume(
                str(session.id),
                human_input,
                checkpointer=checkpointer,
                retry_backoff_seconds=self._retry_backoff,
            )
        else:
            # 无挂起检查点（例如运行中被中断后取消）：从初始状态重新执行当前会话状态图。
            state = await graph.run(
                self._initial_state(session, {}),
                session_id=str(session.id),
                checkpointer=checkpointer,
                retry_backoff_seconds=self._retry_backoff,
            )
        elapsed = time.perf_counter() - started
        await self._handle_result(session, state, graph, elapsed)
        if state.get("status") == "failed":
            error = state.get("error") or {}
            code = error.get("code", "GRAPH_NODE_ERROR")
            message = error.get("message", "确认处理失败")
            if code == "INVALID_ARGUMENTS":
                raise ApiError(400, 40001, message)
            raise ApiError(409, 40903, message)
        result = state.get("confirmation_result")
        return dict(result) if isinstance(result, dict) else None

    def _initial_state(self, session: AgentSessionRecord, input_data: dict[str, Any]) -> dict[str, Any]:
        context = session.context or {}
        prompt = get_prompt(session.session_type).prompt_version  # type: ignore[arg-type]
        state: dict[str, Any] = {
            "session_id": session.id,
            "user_id": session.user_id,
            "session_type": session.session_type,
            "work_id": session.work_id,
            "prompt_version": prompt,
            "status": "running",
            "visited": [],
            "input_message": input_data.get("message") or "",
            "requested_versions": context.get("requested_versions") or input_data.get("versions") or list(ALL_VERSIONS),
            "instructions": context.get("instructions") or input_data.get("instructions") or input_data.get("message"),
            "token_usage": int(session.total_tokens or 0),
            "degraded": False,
        }
        if session.status in {"active", "queued"} and session.phase not in {"queued", "created"}:
            state["status"] = "running"
        return state

    def _build_graph(self, session: AgentSessionRecord) -> StateGraph:
        if session.session_type == "analysis":
            return self._analysis_graph(session)
        if session.session_type == "market_match":
            return self._market_graph(session)
        if session.session_type == "copywriting":
            return self._copywriting_graph(session)
        raise ValueError(f"不支持的会话类型：{session.session_type}")

    # ------------------------------------------------------------------ 通用更新/事件/工具
    def _task_id(self, session: AgentSessionRecord) -> int | None:
        value = (session.context or {}).get("task_id")
        return value if isinstance(value, int) else None

    async def _update_session(
        self, session: AgentSessionRecord, changes: dict[str, Any], *, context_updates: dict[str, Any] | None = None
    ) -> AgentSessionRecord:
        updates = dict(changes)
        if context_updates is not None:
            latest = await self._store.get_session(session.id)
            context = dict((latest.context if latest is not None else session.context) or {})
            context.update(context_updates)
            updates["context"] = context
        updated = await self._store.update_session(session.id, updates, now=self._clock())
        for field_name in (
            "status",
            "phase",
            "resumable_phase",
            "context",
            "current_step",
            "progress",
            "last_message_preview",
            "prompt_version",
            "total_tokens",
            "total_latency",
            "updated_at",
        ):
            setattr(session, field_name, getattr(updated, field_name))
        return updated

    async def _emit_progress(
        self,
        session: AgentSessionRecord,
        *,
        phase: str,
        current_step: str,
        progress: float,
        status: str = "active",
        content_delta: str | None = None,
    ) -> None:
        if self._publisher is None:
            return
        try:
            await self._publisher.progress(
                session_id=session.id,
                task_id=self._task_id(session),
                status=status,
                phase=phase,
                current_step=current_step,
                progress=progress,
                content_delta=content_delta,
            )
        except Exception:  # noqa: BLE001 - 推送失败不影响状态机执行
            return

    async def _set_phase(
        self,
        session: AgentSessionRecord,
        *,
        phase: str,
        current_step: str,
        progress: float,
        status: str = "active",
        context_updates: dict[str, Any] | None = None,
    ) -> None:
        await self._update_session(
            session,
            {
                "status": status,
                "phase": phase,
                "current_step": current_step,
                "progress": progress,
                "last_message_preview": current_step[:100],
            },
            context_updates=context_updates,
        )
        await self._emit_progress(session, phase=phase, current_step=current_step, progress=progress, status=status)

    async def _save_agent_message(
        self, session: AgentSessionRecord, content: str, *, content_type: str = "text", sender: str = "agent"
    ) -> None:
        text = content if len(content) <= 4000 else content[:4000]
        await self._store.add_message(
            session_id=session.id, sender=sender, content=text, content_type=content_type, now=self._clock()
        )
        await self._update_session(session, {"last_message_preview": text.replace("\n", " ")[:100]})

    def _tool_context(self, session: AgentSessionRecord, *, usage: ToolUsage | None = None) -> ToolContext:
        context = session.context or {}
        role = context.get("role", "inheritor")
        certified = bool(context.get("is_certified", role == "inheritor"))
        return ToolContext(
            user_id=session.user_id, role=role, is_certified=certified, session_id=session.id, usage=usage
        )

    async def _run_tool(
        self,
        session: AgentSessionRecord,
        state: dict[str, Any],
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        usage = ToolUsage()
        started = time.perf_counter()
        status = "success"
        error_message: str | None = None
        output: dict[str, Any] = {}
        try:
            result = await self._registry.execute(name, arguments, self._tool_context(session, usage=usage))
            output = result.output
        except ToolError as exc:
            status = "timeout" if exc.code == "TOOL_TIMEOUT" else "error"
            error_message = exc.message[:500]
            latency = time.perf_counter() - started
            # 工具失败前若已发生模型调用（如输出校验重试、预算熔断或下游报错），已耗用量仍需记账。
            state["token_usage"] = int(state.get("token_usage", 0)) + usage.tokens
            await self._record_tool_call(
                session,
                state,
                name,
                arguments,
                {},
                status,
                error_message,
                latency,
                usage.tokens,
                estimated_cost=usage.cost_value,
                usage_detail=usage.detail(),
            )
            raise
        latency = time.perf_counter() - started
        if usage.has_calls:
            tokens = usage.tokens
        else:
            tokens = int(output.get("token_usage") or 0) if isinstance(output, dict) else 0
        state["token_usage"] = int(state.get("token_usage", 0)) + tokens
        record = await self._record_tool_call(
            session,
            state,
            name,
            arguments,
            output,
            status,
            error_message,
            latency,
            tokens,
            estimated_cost=usage.cost_value,
            usage_detail=usage.detail(),
        )
        if name == "analyze_work_image" and record is not None:
            state["analyze_tool_call_id"] = record.id
        return output

    async def _record_tool_call(
        self,
        session: AgentSessionRecord,
        state: dict[str, Any],
        name: str,
        arguments: dict[str, Any],
        output: dict[str, Any],
        status: str,
        error_message: str | None,
        latency: float,
        tokens: int,
        *,
        estimated_cost: float = 0.0,
        usage_detail: dict[str, Any] | None = None,
    ) -> Any:
        del state
        input_summary = sanitize_summary(arguments)
        output_summary = sanitize_summary(output) if output else None
        if usage_detail:
            # 输入/输出/缓存 token 明细随摘要落库，便于按工具调用对账；仅含调用元数据，不含提示词正文。
            if isinstance(output_summary, dict):
                output_summary = {**output_summary, "llm_usage": usage_detail}
            else:
                output_summary = {"llm_usage": usage_detail}
        record = await self._store.add_tool_call(
            session_id=session.id,
            tool_name=name,
            tool_input=input_summary if isinstance(input_summary, dict) else {"value": input_summary},
            tool_output=output_summary if isinstance(output_summary, dict) else None,
            status=status,
            error_message=error_message,
            latency=max(0.0, latency),
            tokens_used=max(0, int(tokens)),
            estimated_cost=max(0.0, float(estimated_cost)),
            now=self._clock(),
        )
        if self._publisher is None:
            return record
        task_id = self._task_id(session)
        try:
            await self._publisher.tool_call(
                session_id=session.id,
                task_id=task_id,
                status="active",
                phase=session.phase if session.phase else "analyzing",
                tool_call_id=record.id,
                tool_name=name,
                tool_status=status,
                input_summary=record.tool_input,
                output_summary=record.tool_output,
                latency=round(latency, 3),
                error_message=error_message,
            )
        except Exception:  # noqa: BLE001
            return record
        return record

    # ------------------------------------------------------------------ 结果处理
    @staticmethod
    def _draft_ids_from_state(state: dict[str, Any]) -> list[int]:
        drafts = state.get("drafts") or []
        ids = [
            item.get("draft_id") for item in drafts if isinstance(item, dict) and isinstance(item.get("draft_id"), int)
        ]
        if ids:
            return ids
        return [item for item in (state.get("draft_ids") or []) if isinstance(item, int)]

    async def _handle_result(
        self, session: AgentSessionRecord, state: dict[str, Any], graph: StateGraph, elapsed: float
    ) -> None:
        status = state.get("status")
        total_tokens = int(state.get("token_usage") or 0)
        total_latency = round(float(session.total_latency or 0.0) + max(0.0, elapsed), 3)
        if status == "waiting_input":
            interrupt = state.get("interrupt") or {}
            node = interrupt.get("node")
            question = str(interrupt.get("question") or "等待用户输入")
            payload = interrupt.get("payload") or {}
            if node == "waiting_craft_confirmation":
                await self._set_phase(
                    session,
                    phase="waiting_craft_confirmation",
                    current_step="等待确认工艺",
                    progress=0.5,
                    context_updates={"pending_interrupt": interrupt, "confirmation_type": None},
                )
                await self._save_agent_message(session, question, sender="agent")
            elif node == "collect_pricing_inputs":
                await self._set_phase(
                    session,
                    phase="waiting_pricing_inputs",
                    current_step="等待补充定价输入",
                    progress=0.45,
                    context_updates={"pending_interrupt": interrupt, "confirmation_type": None},
                )
                await self._save_agent_message(session, question, sender="agent")
            else:
                confirmation_type = payload.get("confirmation_type")
                phase = "reviewing" if confirmation_type == "copywriting" else "confirming"
                await self._set_phase(
                    session,
                    phase=phase,
                    current_step=question[:100],
                    progress=0.8,
                    context_updates={
                        "pending_interrupt": interrupt,
                        "confirmation_type": confirmation_type,
                    },
                )
                await self._save_agent_message(session, question, sender="agent")
                if self._publisher is not None and confirmation_type in {"pricing", "copywriting", "publish"}:
                    try:
                        await self._publisher.confirm_required(
                            session_id=session.id,
                            task_id=self._task_id(session),
                            phase=phase,
                            confirmation_id=session.id,
                            confirmation_type=confirmation_type,
                            prompt=question[:1000],
                            payload=payload.get("payload_data") or {},
                            allowed_actions=list(payload.get("allowed_actions") or ["approve", "modify", "reject"]),
                            expires_at=None,
                        )
                    except Exception:  # noqa: BLE001
                        pass
            await self._update_session(
                session,
                {"total_tokens": total_tokens, "total_latency": total_latency},
            )
            return
        if status == "failed":
            error = state.get("error") or {}
            code = str(error.get("code") or "GRAPH_NODE_ERROR")
            message = str(error.get("message") or "执行失败")[:500]
            await self._set_phase(
                session,
                phase="failed",
                current_step="执行失败",
                progress=float(session.progress or 0),
                status="failed",
                context_updates={"confirmation_type": None, "pending_interrupt": None},
            )
            await self._update_session(session, {"total_tokens": total_tokens, "total_latency": total_latency})
            await self._save_agent_message(session, f"执行失败：{message}", sender="system")
            await self._update_session(session, {}, context_updates={"last_error": {"code": code, "message": message}})
            if session.session_type == "analysis" and session.work_id is not None:
                await self._rollback_analysis_work(session)
            await self._finalize_task(session, succeeded=False, error_code=code, error_message=message)
            if self._publisher is not None:
                try:
                    await self._publisher.error(
                        session_id=session.id,
                        task_id=self._task_id(session),
                        status="failed",
                        phase="failed",
                        code=_phase_error_code(code),
                        message=message,
                        retryable=False,
                    )
                except Exception:  # noqa: BLE001
                    pass
            return

        # completed
        work_id = state.get("work_id") if isinstance(state.get("work_id"), int) else session.work_id
        analysis_id = state.get("analysis_id") if isinstance(state.get("analysis_id"), int) else None
        draft_ids = self._draft_ids_from_state(state)
        publish_record_id = state.get("publish_record_id") if isinstance(state.get("publish_record_id"), int) else None
        await self._set_phase(
            session,
            phase="completed",
            current_step="已完成",
            progress=1.0,
            status="completed",
            context_updates={"confirmation_type": None, "pending_interrupt": None, "last_error": None},
        )
        await self._finalize_task(session, succeeded=True)
        await self._update_session(session, {"total_tokens": total_tokens, "total_latency": total_latency})
        await self._save_agent_message(
            session,
            json.dumps(
                {
                    "type": "completed",
                    "work_id": work_id,
                    "analysis_id": analysis_id,
                    "draft_ids": draft_ids,
                    "publish_record_id": publish_record_id,
                    "degraded": bool(state.get("degraded")),
                },
                ensure_ascii=False,
            ),
            content_type="json",
        )
        if self._publisher is not None:
            try:
                await self._publisher.completed(
                    session_id=session.id,
                    task_id=self._task_id(session),
                    work_id=work_id,
                    analysis_id=analysis_id,
                    draft_ids=draft_ids,
                    publish_record_id=publish_record_id,
                    total_tokens=total_tokens,
                    total_latency=total_latency,
                )
            except Exception:  # noqa: BLE001
                pass

    async def _rollback_analysis_work(self, session: AgentSessionRecord) -> None:
        """分析失败时按发起前的作品状态精确回滚，避免把已分析作品错误退回草稿。"""

        try:
            if session.session_type != "analysis" or session.work_id is None:
                return
            latest = await self._store.get_session(session.id) or session
            target = str((latest.context or {}).get("previous_work_status") or "draft")
            if target not in {"draft", "analyzed"}:
                target = "draft"
            work = await self._store.get_work(session.work_id)
            if work is not None and work.status == "analyzing":
                await self._store.transition_work_status(
                    work_id=session.work_id, expected_status="analyzing", new_status=target
                )
        except Exception:  # noqa: BLE001 - 回退失败留给人工/运维处理，不覆盖原始错误
            return

    async def _finalize_task(
        self,
        session: AgentSessionRecord,
        *,
        succeeded: bool,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        task_id = self._task_id(session)
        if task_id is None or self._task_store is None:
            return
        finalize = getattr(self._task_store, "finalize_resumed_task", None)
        if not callable(finalize):
            return
        try:
            await finalize(
                task_id,
                self._clock(),
                succeeded=succeeded,
                error_code=error_code,
                error_message=error_message,
            )
        except Exception:  # noqa: BLE001 - 任务台账收尾失败不覆盖主流程结果
            return

    # ------------------------------------------------------------------ 分析状态图
    def _analysis_graph(self, session: AgentSessionRecord) -> StateGraph:
        graph = StateGraph(name="analysis_runtime")

        async def load_context(state: dict[str, Any]) -> dict[str, Any]:
            work_id = state.get("work_id")
            work = await self._store.get_work(work_id) if isinstance(work_id, int) else None
            if work is None or work.deleted_at is not None:
                raise ToolError("WORK_NOT_FOUND", "作品不存在或已删除")
            if work.inheritor_user_id != session.user_id:
                raise ToolError("FORBIDDEN", "无权分析该作品")
            await self._set_phase(session, phase="analyzing", current_step="准备分析作品", progress=0.1)
            return {**state, "work_id": work.id, "work_title": work.title}

        async def analyze_image(state: dict[str, Any]) -> dict[str, Any]:
            output = await self._run_tool(session, state, "analyze_work_image", {"work_id": state["work_id"]})
            uncertain = bool(output.get("uncertain_fields"))
            await self._set_phase(
                session,
                phase="analyzing",
                current_step="完成图像分析",
                progress=0.4,
                context_updates={},
            )
            next_state = {
                **state,
                "analysis": output,
                "needs_craft_confirmation": uncertain,
                "degraded": bool(state.get("degraded")) or bool(output.get("degraded")),
            }
            # 中间分析只保存在图状态中，work_analysis 正式表在 generate_report 成功后一次性写入。
            return next_state

        def after_analyze(state: dict[str, Any]) -> str:
            if state.get("needs_craft_confirmation") and not state.get("confirmed_craft"):
                return "waiting_craft_confirmation"
            return "search_knowledge"

        async def waiting_craft_confirmation(state: dict[str, Any]) -> dict[str, Any]:
            human = state.get("human_input")
            if isinstance(human, dict) and (human.get("craft_type") or human.get("action") == "confirm_craft"):
                craft_type = human.get("craft_type")
                sub_type = human.get("sub_type")
                if craft_type not in CRAFT_SUB_TYPES:
                    raise ToolError("INVALID_ARGUMENTS", "工艺类型编码不合法")
                if sub_type is not None and sub_type not in CRAFT_SUB_TYPES[craft_type]:
                    raise ToolError("INVALID_ARGUMENTS", "子类编码不属于当前工艺")
                state = dict(state)
                state["confirmed_craft"] = {"craft_type": craft_type, "sub_type": sub_type}
                state["needs_craft_confirmation"] = False
                state.pop("human_input", None)
                await self._set_phase(
                    session,
                    phase="searching",
                    current_step="已确认工艺，检索知识库",
                    progress=0.55,
                    context_updates={"confirmed_craft": state["confirmed_craft"], "pending_interrupt": None},
                )
                return state
            analysis = state.get("analysis") or {}
            # 低置信度等待人工确认期间不写正式分析表、不置 analyzed，作品保持 analyzing。
            payload = {
                "candidates": {
                    "craft_type": analysis.get("craft_type"),
                    "craft_confidence": analysis.get("craft_confidence"),
                    "sub_type": analysis.get("sub_type"),
                    "sub_confidence": analysis.get("sub_confidence"),
                },
                "uncertain_fields": analysis.get("uncertain_fields") or [],
                "allowed_reply": (
                    "请通过消息提交确认的工艺类型与子类编码，例如 "
                    '{"craft_type":"ceramic","sub_type":"blue_and_white"}'
                ),
            }
            raise GraphInterrupt(
                "工艺或子类识别置信度低于 0.6，请确认工艺类型与子类编码",
                payload,
            )

        async def search_knowledge(state: dict[str, Any]) -> dict[str, Any]:
            analysis = state.get("analysis") or {}
            craft = (state.get("confirmed_craft") or {}).get("craft_type") or analysis.get("craft_type")
            sub = (state.get("confirmed_craft") or {}).get("sub_type") or analysis.get("sub_type")
            if sub is not None and (craft not in CRAFT_SUB_TYPES or sub not in CRAFT_SUB_TYPES[craft]):
                sub = None
            terms = [state.get("work_title") or "", analysis.get("style_description") or ""]
            terms.extend(analysis.get("visible_details") or [])
            if state.get("input_message"):
                terms.append(str(state["input_message"]))
            query = " ".join(str(item) for item in terms if item).strip() or "传统工艺 技法"
            top_k = (session.context or {}).get("knowledge_top_k", 3)
            arguments: dict[str, Any] = {"query": query[:200], "craft_type": craft, "top_k": top_k}
            if sub is not None:
                arguments["sub_type"] = sub
            output = await self._run_tool(session, state, "search_knowledge", arguments)
            await self._set_phase(
                session,
                phase="searching",
                current_step="检索知识库",
                progress=0.65,
                context_updates={"knowledge_degraded": bool(output.get("degraded"))},
            )
            return {
                **state,
                "knowledge": output.get("results") or [],
                "knowledge_degraded": bool(output.get("degraded")),
                "degraded": bool(state.get("degraded")) or bool(output.get("degraded")),
            }

        async def generate_report(state: dict[str, Any]) -> dict[str, Any]:
            analysis = state.get("analysis") or {}
            focus = str(state.get("input_message") or "")[:200]
            arguments: dict[str, Any] = {"work_id": state["work_id"]}
            if focus:
                arguments["focus"] = focus
            # generate_suggestions 处理器从 work_analysis 表读取分析事实；首次分析的作品尚无历史行，
            # 需先将本轮真实推理结果落库（suggestions 留空），下方正式 save_work_analysis 会按 work_id upsert 覆盖。
            if await self._store.get_work_analysis(state["work_id"]) is None:
                prelim = WorkAnalysisRecord(
                    id=0,
                    work_id=state["work_id"],
                    task_id=self._task_id(session),
                    analysis_version=str(analysis.get("analysis_version") or "analysis-v1")[:50],
                    craft_type_pred=str(analysis.get("craft_type")),
                    craft_confidence=float(analysis.get("craft_confidence") or 0.0),
                    sub_type_pred=analysis.get("sub_type"),
                    sub_confidence=analysis.get("sub_confidence"),
                    style_tags=list(analysis.get("style_tags") or []),
                    style_vector=analysis.get("style_vector"),
                    style_embedding_model=analysis.get("style_embedding_model"),
                    style_embedding_version=analysis.get("style_embedding_version"),
                    style_description=analysis.get("style_description"),
                    visible_details=list(analysis.get("visible_details") or []),
                    complexity_score=analysis.get("complexity_score"),
                    quality_score=analysis.get("quality_score"),
                    grad_cam_urls=list(analysis.get("grad_cam_urls") or []),
                    vl_review=analysis.get("vl_review"),
                    suggestions=[],
                    model_version="analysis-pending",
                    inference_time=float(analysis.get("inference_time") or 0.0),
                    token_usage=int(state.get("token_usage", 0)),
                )
                await self._store.save_work_analysis(prelim)
            output = await self._run_tool(session, state, "generate_suggestions", arguments)
            work = await self._store.get_work(state["work_id"])
            assert work is not None
            model_versions = analysis.get("model_versions") or {}
            # 推理服务实际返回 image_model；优先读取真实键名，不再截断完整版本号。
            image_version = str(
                model_versions.get("image_model")
                or model_versions.get("classifier")
                or model_versions.get("image")
                or model_versions.get("classifier_version")
                or "efficientnet-b0"
            )
            vl_version = str(model_versions.get("vl") or "unavailable")
            text_version = str(output.get("model_version") or "template")
            compact_version = f"{image_version};{vl_version};{text_version}"
            record = WorkAnalysisRecord(
                id=0,
                work_id=work.id,
                task_id=self._task_id(session),
                analysis_version=str(analysis.get("analysis_version") or "analysis-v1")[:50],
                craft_type_pred=str(analysis.get("craft_type")),
                craft_confidence=float(analysis.get("craft_confidence") or 0.0),
                sub_type_pred=analysis.get("sub_type"),
                sub_confidence=analysis.get("sub_confidence"),
                style_tags=list(analysis.get("style_tags") or []),
                style_vector=analysis.get("style_vector"),
                style_embedding_model=analysis.get("style_embedding_model"),
                style_embedding_version=analysis.get("style_embedding_version"),
                style_description=analysis.get("style_description"),
                visible_details=list(analysis.get("visible_details") or []),
                complexity_score=analysis.get("complexity_score"),
                quality_score=analysis.get("quality_score"),
                grad_cam_urls=list(analysis.get("grad_cam_urls") or []),
                vl_review=analysis.get("vl_review"),
                suggestions=list(output.get("suggestions") or []),
                model_version=compact_version,
                inference_time=float(analysis.get("inference_time") or 0.0),
                token_usage=int(state.get("token_usage", 0)),
            )
            saved = await self._store.save_work_analysis(record)
            if work.status == "analyzing":
                await self._store.transition_work_status(
                    work_id=work.id, expected_status="analyzing", new_status="analyzed"
                )
            await self._backfill_analysis_tool_call(state, saved.id)
            await self._set_phase(
                session,
                phase="generating",
                current_step="生成改进建议",
                progress=0.9,
                context_updates={"analysis_id": saved.id},
            )
            return {
                **state,
                "analysis_id": saved.id,
                "work_id": work.id,
                "suggestions_output": output,
                "draft_ids": [],
                "degraded": bool(state.get("degraded")) or bool(output.get("degraded")),
                "token_usage": int(state.get("token_usage", 0)),
            }

        graph.add_node("load_context", load_context)
        graph.add_node("analyze_image", analyze_image)
        graph.add_node("waiting_craft_confirmation", waiting_craft_confirmation)
        graph.add_node("search_knowledge", search_knowledge)
        graph.add_node("generate_report", generate_report)
        graph.set_entry("load_context")
        graph.add_edge("load_context", "analyze_image")
        graph.add_edge("analyze_image", after_analyze)
        graph.add_edge("waiting_craft_confirmation", "search_knowledge")
        graph.add_edge("search_knowledge", "generate_report")
        graph.add_edge("generate_report", END)
        return graph

    async def _backfill_analysis_tool_call(self, state: dict[str, Any], analysis_id: int) -> None:
        """正式分析记录落库后回填 analyze_work_image 工具调用台账中的真实 analysis_id。"""

        tool_call_id = state.get("analyze_tool_call_id")
        updater = getattr(self._store, "update_tool_call_output", None)
        if not isinstance(tool_call_id, int) or not callable(updater):
            return
        try:
            await updater(
                tool_call_id,
                {"analysis_id": analysis_id, "style_vector_ref": f"work_analysis:{analysis_id}"},
            )
        except Exception:  # noqa: BLE001 - 回填失败不阻断分析完成
            return

    # ------------------------------------------------------------------ 市场匹配状态图
    def _market_graph(self, session: AgentSessionRecord) -> StateGraph:
        graph = StateGraph(name="market_match_runtime")

        async def load_context(state: dict[str, Any]) -> dict[str, Any]:
            work_id = state.get("work_id")
            work = await self._store.get_work(work_id) if isinstance(work_id, int) else None
            if work is None or work.deleted_at is not None:
                raise ToolError("WORK_NOT_FOUND", "作品不存在或已删除")
            if work.inheritor_user_id != session.user_id:
                raise ToolError("FORBIDDEN", "无权操作该作品")
            if work.status != "analyzed":
                raise ToolError("WORK_NOT_READY", "作品尚未完成分析，无法进行市场匹配")
            await self._set_phase(session, phase="querying", current_step="查询市场趋势", progress=0.15)
            return {
                **state,
                "work_id": work.id,
                "work_snapshot": {"craft_type": work.craft_type, "sub_type": work.sub_type},
            }

        async def query_market(state: dict[str, Any]) -> dict[str, Any]:
            work = await self._store.get_work(state["work_id"])
            assert work is not None
            arguments: dict[str, Any] = {"craft_type": work.craft_type, "time_range": "6m"}
            if work.sub_type is not None:
                arguments["sub_type"] = work.sub_type
            output = await self._run_tool(session, state, "query_market_trend", arguments)
            await self._set_phase(session, phase="querying", current_step="查询市场趋势", progress=0.25)
            return {**state, "market_trend": output}

        async def match_buyers(state: dict[str, Any]) -> dict[str, Any]:
            output = await self._run_tool(session, state, "match_buyers", {"work_id": state["work_id"], "limit": 5})
            await self._set_phase(session, phase="matching", current_step="匹配买家与渠道", progress=0.4)
            return {**state, "market_matches": output}

        async def collect_pricing_inputs(state: dict[str, Any]) -> dict[str, Any]:
            if state.get("pricing_inputs"):
                state = dict(state)
                state.pop("human_input", None)
                return state
            human = state.get("human_input")
            if isinstance(human, dict) and human.get("action") == "submit_pricing_inputs":
                inputs = human.get("pricing_inputs") or {}
                if not inputs.get("material_cost") or not inputs.get("hours_spent"):
                    raise ToolError("INVALID_ARGUMENTS", "定价输入不完整")
                state = dict(state)
                state["pricing_inputs"] = inputs
                state.pop("human_input", None)
                await self._update_session(
                    session, {}, context_updates={"pricing_inputs": inputs, "pending_interrupt": None}
                )
                return state
            raise GraphInterrupt(
                "请提供本件作品的材料成本与制作工时，并说明是否采用平台默认小时费率",
                {
                    "confirmation_type": "pricing_inputs",
                    "pricing_hint": (
                        "请通过消息提交，例如 " '{"material_cost":"120.00","hours_spent":10,"hourly_rate":"50.00"}'
                    ),
                },
            )

        async def calculate_pricing(state: dict[str, Any]) -> dict[str, Any]:
            inputs = state.get("pricing_inputs") or {}
            arguments: dict[str, Any] = {
                "work_id": state["work_id"],
                "material_cost": float(inputs["material_cost"]),
                "hours_spent": float(inputs["hours_spent"]),
            }
            if inputs.get("hourly_rate") is not None:
                arguments["hourly_rate"] = float(inputs["hourly_rate"])
            output = await self._run_tool(session, state, "calculate_pricing", arguments)
            await self._set_phase(session, phase="pricing", current_step="计算定价建议", progress=0.6)
            state = dict(state)
            state["pricing"] = output
            state["recalculate"] = False
            return state

        async def await_confirmation(state: dict[str, Any]) -> dict[str, Any]:
            if state.get("confirmation_stage") == "copywriting":
                return await self._handle_copy_review(session, state, copy_phase="reviewing")
            human = state.get("human_input")
            pricing = state.get("pricing") or {}
            if not isinstance(human, dict):
                raise GraphInterrupt(
                    "请确认定价建议，可选择通过、修改成本/工时/费率或拒绝",
                    {
                        "confirmation_type": "pricing",
                        "payload_data": {
                            "pricing_id": pricing.get("pricing_id"),
                            "work_id": state.get("work_id"),
                            "currency": "CNY",
                            "suggested_min": pricing.get("suggested_min"),
                            "suggested_max": pricing.get("suggested_max"),
                            "suggested_price": pricing.get("suggested_price"),
                            "pricing_logic": pricing.get("pricing_logic"),
                            "data_deadline": pricing.get("data_deadline"),
                        },
                        "allowed_actions": ["approve", "modify", "reject"],
                    },
                )
            action = human.get("action")
            modifications = human.get("modifications")
            confirmed_by = human.get("confirmed_by")
            confirmed_at = human.get("confirmed_at") or iso_time(self._clock())
            confirmed_dt = self._clock()
            if action == "modify":
                if not isinstance(modifications, dict):
                    raise ToolError("INVALID_ARGUMENTS", "定价修改参数不合法")
                await self._update_session(session, {}, context_updates={"pricing_inputs": modifications})
                confirmation = await self._store.add_confirmation(
                    session_id=session.id,
                    confirmation_type="pricing",
                    action="modify",
                    modifications=modifications,
                    needs_copywriting=None,
                    confirmed_by=int(confirmed_by),
                    confirmed_at=confirmed_dt,
                    content_hash=hashlib.sha256(json.dumps(modifications, sort_keys=True).encode()).hexdigest(),
                )
                state["confirmation_result"] = {
                    "confirmation_id": confirmation.id,
                    "confirmed_at": confirmed_at,
                    "confirmation_type": "pricing",
                }
                inputs = dict(state.get("pricing_inputs") or {})
                inputs.update(
                    {
                        key: modifications[key]
                        for key in ("material_cost", "hours_spent", "hourly_rate")
                        if key in modifications
                    }
                )
                state["pricing_inputs"] = inputs
                state["recalculate"] = True
                state["confirmation_stage"] = "pricing"
                state.pop("human_input", None)
                return state
            if action == "reject":
                confirmation = await self._store.add_confirmation(
                    session_id=session.id,
                    confirmation_type="pricing",
                    action="reject",
                    modifications=None,
                    needs_copywriting=None,
                    confirmed_by=int(confirmed_by),
                    confirmed_at=confirmed_dt,
                    content_hash=None,
                )
                state["confirmation_result"] = {
                    "confirmation_id": confirmation.id,
                    "confirmed_at": confirmed_at,
                    "confirmation_type": "pricing",
                }
                state["outcome"] = "cancelled"
                state["confirmation_stage"] = "completed"
                state.pop("human_input", None)
                return state
            if action == "approve":
                needs_copywriting = human.get("needs_copywriting")
                if not isinstance(needs_copywriting, bool):
                    raise ToolError("INVALID_ARGUMENTS", "定价确认通过时必须明确是否需要文案")
                try:
                    pricing_response = await self._market.confirm_pricing(
                        self._principal(session),
                        int(pricing["pricing_id"]),
                        ConfirmPricingRequest(
                            price_min=Decimal(str(pricing["suggested_min"])),
                            price_max=Decimal(str(pricing["suggested_max"])),
                            note=None,
                            expected_work_status="analyzed",
                        ),
                    )
                except ApiError as exc:
                    raise ToolError("CONFIRMATION_STALE", exc.message) from exc
                confirmation = await self._store.add_confirmation(
                    session_id=session.id,
                    confirmation_type="pricing",
                    action="approve",
                    modifications=None,
                    needs_copywriting=needs_copywriting,
                    confirmed_by=int(confirmed_by),
                    confirmed_at=confirmed_dt,
                    content_hash=hashlib.sha256(
                        f"{pricing.get('pricing_id')}:{pricing_response['price_min']}:{pricing_response['price_max']}".encode()
                    ).hexdigest(),
                )
                state["confirmation_result"] = {
                    "confirmation_id": confirmation.id,
                    "confirmed_at": confirmed_at,
                    "confirmation_type": "pricing",
                }
                state.pop("human_input", None)
                state["needs_copywriting"] = needs_copywriting
                if not needs_copywriting:
                    state["confirmation_stage"] = "completed"
                    state["outcome"] = "completed"
                    return state
                requested = state.get("requested_versions") or list(ALL_VERSIONS)
                if not isinstance(requested, list) or any(item not in ALL_VERSIONS for item in requested):
                    requested = list(ALL_VERSIONS)
                instructions = state.get("instructions") or ""
                await self._set_phase(session, phase="copywriting", current_step="生成文案草稿", progress=0.75)
                copy_output = await self._run_tool(
                    session,
                    state,
                    "generate_copywriting",
                    {
                        "work_id": state["work_id"],
                        "versions": requested,
                        "tone": "plain",
                        "user_requirements": str(instructions)[:500],
                        "base_revision": 0,
                    },
                )
                state["drafts"] = copy_output.get("copies") or []
                state["draft_ids"] = copy_output.get("draft_ids") or []
                state["degraded"] = bool(state.get("degraded")) or bool(copy_output.get("degraded"))
                state["confirmation_stage"] = "copywriting"
                state.pop("human_input", None)
                await self._update_session(
                    session, {}, context_updates={"confirmation_type": "copywriting", "draft_ids": state["draft_ids"]}
                )
                raise GraphInterrupt("请审阅生成的文案草稿并确认", self._copy_review_payload(state, include_type=True))
            raise ToolError("INVALID_ARGUMENTS", "不支持的确认动作")

        def market_edge(state: dict[str, Any]) -> str:
            if state.get("recalculate"):
                return "collect_pricing_inputs"
            return END

        graph.add_node("load_context", load_context)
        graph.add_node("query_market", query_market)
        graph.add_node("match_buyers", match_buyers)
        graph.add_node("collect_pricing_inputs", collect_pricing_inputs)
        graph.add_node("calculate_pricing", calculate_pricing)
        graph.add_node("await_confirmation", await_confirmation)
        graph.set_entry("load_context")
        graph.add_edge("load_context", "query_market")
        graph.add_edge("query_market", "match_buyers")
        graph.add_edge("match_buyers", "collect_pricing_inputs")
        graph.add_edge("collect_pricing_inputs", "calculate_pricing")
        graph.add_edge("calculate_pricing", "await_confirmation")
        graph.add_edge("await_confirmation", market_edge)
        return graph

    # ------------------------------------------------------------------ 文案状态图
    def _copywriting_graph(self, session: AgentSessionRecord) -> StateGraph:
        graph = StateGraph(name="copywriting_runtime")

        async def load_context(state: dict[str, Any]) -> dict[str, Any]:
            work_id = state.get("work_id")
            work = await self._store.get_work(work_id) if isinstance(work_id, int) else None
            if work is None or work.deleted_at is not None:
                raise ToolError("WORK_NOT_FOUND", "作品不存在或已删除")
            if work.inheritor_user_id != session.user_id:
                raise ToolError("FORBIDDEN", "无权生成该作品文案")
            if work.status not in {"matched", "published"}:
                raise ToolError("WORK_NOT_READY", "作品尚未完成定价确认，无法生成文案")
            requested = state.get("requested_versions") or list(ALL_VERSIONS)
            if not isinstance(requested, list) or not requested or any(item not in ALL_VERSIONS for item in requested):
                requested = list(ALL_VERSIONS)
            await self._set_phase(session, phase="preparing", current_step="准备文案生成", progress=0.1)
            return {**state, "work_id": work.id, "requested_versions": requested}

        async def generate_drafts(state: dict[str, Any]) -> dict[str, Any]:
            instructions = state.get("instructions") or ""
            output = await self._run_tool(
                session,
                state,
                "generate_copywriting",
                {
                    "work_id": state["work_id"],
                    "versions": state.get("requested_versions") or list(ALL_VERSIONS),
                    "tone": "plain",
                    "user_requirements": str(instructions)[:500],
                    "base_revision": 0,
                },
            )
            await self._set_phase(
                session, phase="generating", current_step="生成文案草稿", progress=0.5, context_updates={}
            )
            return {
                **state,
                "drafts": output.get("copies") or [],
                "draft_ids": output.get("draft_ids") or [],
                "degraded": bool(state.get("degraded")) or bool(output.get("degraded")),
            }

        async def await_confirmation(state: dict[str, Any]) -> dict[str, Any]:
            return await self._handle_copy_review(session, state, copy_phase="reviewing", initial_raise=True)

        graph.add_node("load_context", load_context)
        graph.add_node("generate_drafts", generate_drafts)
        graph.add_node("await_confirmation", await_confirmation)
        graph.set_entry("load_context")
        graph.add_edge("load_context", "generate_drafts")
        graph.add_edge("generate_drafts", "await_confirmation")
        graph.add_edge("await_confirmation", END)
        return graph

    def _principal(self, session: AgentSessionRecord) -> Any:
        from types import SimpleNamespace

        return SimpleNamespace(user=SimpleNamespace(id=session.user_id, role="inheritor"))

    def _copy_review_payload(self, state: dict[str, Any], *, include_type: bool = False) -> dict[str, Any]:
        drafts = []
        for item in state.get("drafts") or []:
            drafts.append(
                {
                    "draft_id": item.get("draft_id"),
                    "content_type": item.get("version"),
                    "title": item.get("title"),
                    "content": item.get("content"),
                    "version": item.get("draft_version", 1),
                }
            )
        payload: dict[str, Any] = {
            "payload_data": {"work_id": state.get("work_id"), "drafts": drafts},
            "allowed_actions": ["approve", "modify", "reject"],
        }
        if include_type:
            payload["confirmation_type"] = "copywriting"
        return payload

    async def _handle_copy_review(
        self,
        session: AgentSessionRecord,
        state: dict[str, Any],
        *,
        copy_phase: str = "reviewing",
        initial_raise: bool = False,
    ) -> dict[str, Any]:
        del copy_phase, initial_raise
        human = state.get("human_input")
        drafts = state.get("drafts") or []
        if not isinstance(human, dict):
            await self._update_session(session, {}, context_updates={"confirmation_type": "copywriting"})
            payload = self._copy_review_payload(state)
            raise GraphInterrupt("请审阅生成的文案草稿并确认", {"confirmation_type": "copywriting", **payload})
        action = human.get("action")
        modifications = human.get("modifications")
        confirmed_by = int(human.get("confirmed_by") or session.user_id)
        confirmed_at = human.get("confirmed_at") or iso_time(self._clock())
        now = self._clock()
        if action == "modify":
            if not isinstance(modifications, dict):
                raise ToolError("INVALID_ARGUMENTS", "文案修改参数不合法")
            draft_id = modifications.get("draft_id")
            target = next((item for item in drafts if item.get("draft_id") == draft_id), None)
            if target is None:
                raise ToolError("INVALID_ARGUMENTS", "草稿不属于当前会话")
            current = await self._publish_store.get_draft(draft_id)
            if current is None or current.work_id != state.get("work_id"):
                raise ToolError("INVALID_ARGUMENTS", "草稿不存在或不属于当前作品")
            title = str(modifications["title"])
            content = str(modifications["content"])
            updated = await self._publish_store.update_draft(
                draft_id=draft_id,
                expected_version=current.version,
                changes={
                    "title": title,
                    "content": content,
                    "status": "draft",
                    "review_status": "not_required",
                    "reject_reason": None,
                    "word_count": len(content),
                    "content_hash": content_hash(title, content),
                },
                now=now,
            )
            for item in drafts:
                if item.get("draft_id") == draft_id:
                    item.update({"title": updated.title, "content": updated.content, "draft_version": updated.version})
            state["drafts"] = drafts
            confirmation = await self._store.add_confirmation(
                session_id=session.id,
                confirmation_type="copywriting",
                action="modify",
                modifications=modifications,
                needs_copywriting=None,
                confirmed_by=confirmed_by,
                confirmed_at=now,
                content_hash=content_hash(title, content),
            )
            state["confirmation_result"] = {
                "confirmation_id": confirmation.id,
                "confirmed_at": confirmed_at,
                "confirmation_type": "copywriting",
            }
            state.pop("human_input", None)
            await self._update_session(session, {}, context_updates={"confirmation_type": "copywriting"})
            raise GraphInterrupt(
                "文案已更新，请重新审阅确认", {"confirmation_type": "copywriting", **self._copy_review_payload(state)}
            )
        if action == "reject":
            for item in drafts:
                current = await self._publish_store.get_draft(item["draft_id"])
                if current is None or current.status in {"published", "pending"}:
                    continue
                await self._publish_store.update_draft(
                    draft_id=current.id,
                    expected_version=current.version,
                    changes={"status": "rejected", "reject_reason": "用户拒绝发布"},
                    now=now,
                )
            confirmation = await self._store.add_confirmation(
                session_id=session.id,
                confirmation_type="copywriting",
                action="reject",
                modifications=None,
                needs_copywriting=None,
                confirmed_by=confirmed_by,
                confirmed_at=now,
                content_hash=None,
            )
            state["confirmation_result"] = {
                "confirmation_id": confirmation.id,
                "confirmed_at": confirmed_at,
                "confirmation_type": "copywriting",
            }
            state["outcome"] = "cancelled"
            state["confirmation_stage"] = "completed"
            state.pop("human_input", None)
            state["draft_ids"] = [item["draft_id"] for item in drafts]
            return state
        if action == "approve":
            hashes: list[str] = []
            for item in drafts:
                current = await self._publish_store.get_draft(item["draft_id"])
                if current is None or current.status in {"published", "pending"}:
                    continue
                updated = await self._publish_store.update_draft(
                    draft_id=current.id,
                    expected_version=current.version,
                    changes={"status": "approved", "review_status": "not_required"},
                    now=now,
                )
                item["draft_version"] = updated.version
                hashes.append(updated.content_hash or content_hash(updated.title, updated.content))
            confirmation = await self._store.add_confirmation(
                session_id=session.id,
                confirmation_type="copywriting",
                action="approve",
                modifications=None,
                needs_copywriting=None,
                confirmed_by=confirmed_by,
                confirmed_at=now,
                content_hash=hashlib.sha256("|".join(hashes).encode()).hexdigest() if hashes else None,
            )
            state["confirmation_result"] = {
                "confirmation_id": confirmation.id,
                "confirmed_at": confirmed_at,
                "confirmation_type": "copywriting",
            }
            state["confirmation_stage"] = "completed"
            state["outcome"] = "completed"
            state.pop("human_input", None)
            state["draft_ids"] = [item["draft_id"] for item in drafts]
            return state
        raise ToolError("INVALID_ARGUMENTS", "不支持的确认动作")

    # ------------------------------------------------------------------ 通用对话
    @staticmethod
    def _format_preferences(preferences: dict[str, Any]) -> str:
        """把聚合偏好格式化为可解释的短提示；空字典返回空串，不向提示词注入空段落。"""

        parts: list[str] = []
        tone = preferences.get("copy_tone")
        if tone:
            parts.append(f"常用文案语气={tone}")
        if preferences.get("material_cost") is not None:
            parts.append(f"最近定价材料成本=¥{preferences['material_cost']}")
        if preferences.get("hours_spent") is not None:
            parts.append(f"最近定价工时={preferences['hours_spent']}小时")
        if preferences.get("hourly_rate") is not None:
            parts.append(f"最近小时费率=¥{preferences['hourly_rate']}")
        craft = preferences.get("craft_type")
        sub_type = preferences.get("sub_type")
        if craft:
            parts.append(f"近期作品品类={craft}{('/' + str(sub_type)) if sub_type else ''}")
        style_tags = preferences.get("style_tags")
        if isinstance(style_tags, list) and style_tags:
            parts.append(f"近期风格标签={'、'.join(str(item) for item in style_tags[:5])}")
        if not parts:
            return ""
        return (
            "以下是当前用户本人的历史偏好（来自其最近文案、定价与作品记录，仅本人可见，可关闭；"
            "仅作参考，本轮用户明确要求时以本轮为准）：" + "；".join(parts) + "。"
        )

    async def _load_preference_memory(self, user_id: int) -> str:
        if not self._preference_memory_enabled:
            return ""
        getter = getattr(self._store, "get_user_preferences", None)
        if not callable(getter):
            return ""
        try:
            preferences = await getter(user_id)
        except Exception:  # noqa: BLE001 - 偏好读取失败不阻断对话
            return ""
        if not isinstance(preferences, dict):
            return ""
        return self._format_preferences(preferences)

    @staticmethod
    def _chat_plan(message: str) -> dict[str, Any]:
        """显式规划路由：意图判断 → 工具清单 + 本轮取证指令（纯确定性、可单测）。"""

        text = str(message or "")
        wants_work = any(keyword in text for keyword in CHAT_WORK_KEYWORDS)
        wants_knowledge = any(keyword in text for keyword in CHAT_KNOWLEDGE_KEYWORDS)
        if wants_work and not wants_knowledge:
            intent = "work"
            tools = ["get_work_detail", "list_inheritor_works"]
        elif wants_knowledge and not wants_work:
            intent = "knowledge"
            tools = ["search_knowledge"]
        elif wants_knowledge and wants_work:
            intent = "knowledge_and_work"
            tools = ["search_knowledge", "get_work_detail", "list_inheritor_works"]
        else:
            intent = "general"
            tools = ["search_knowledge", "get_work_detail", "list_inheritor_works"]
        return {"intent": intent, "tools": tools, "directive": CHAT_PLAN_DIRECTIVES[intent]}

    @staticmethod
    def _select_chat_tools(message: str) -> list[str]:
        """按问题意图裁剪工具清单，减少无关工具 schema 与错误调用带来的 token 开销。"""

        return list(AgentRuntime._chat_plan(message)["tools"])

    @staticmethod
    def _collect_knowledge_refs(output: dict[str, Any], observed: set[str]) -> None:
        for field in ("results", "items"):
            rows = output.get(field)
            if not isinstance(rows, list):
                continue
            for item in rows:
                if not isinstance(item, dict):
                    continue
                for key in ("doc_id", "chunk_id", "parent_doc_id"):
                    value = item.get(key)
                    if value is not None:
                        observed.add(str(value))

    @staticmethod
    def _guard_chat_citations(text: str, observed: set[str]) -> tuple[str, bool]:
        """校验回答中显式写出的 doc_id / chunk_id 是否来自本次工具结果，拦截编造引用。"""

        pattern = re.compile(r"(doc_id|chunk_id)\s*[:：=]?\s*([A-Za-z0-9][A-Za-z0-9_\-]*)")
        invalid: list[str] = []
        for match in pattern.finditer(text):
            value = match.group(2)
            if value not in observed and value not in invalid:
                invalid.append(value)
        if not invalid:
            return text, False
        blocked = (
            "回答中的文献引用与本次检索结果不一致，已拦截该回答，避免展示编造的文献或编号。"
            "请缩小问题范围后重试，或直接查看知识检索页面的原始资料。"
        )
        return blocked, True

    async def _load_chat_history(self, session: AgentSessionRecord) -> list[Any]:
        """读取最近消息（按字符预算从最新往前裁剪），避免超长会话后模型“失忆”。"""

        recent_getter = getattr(self._store, "list_recent_messages", None)
        if callable(recent_getter):
            rows = list(await recent_getter(session_id=session.id, limit=CHAT_HISTORY_LIMIT))
        else:
            page_size = CHAT_HISTORY_LIMIT
            first, total = await self._store.list_messages(
                session_id=session.id, after_sequence=0, page=1, page_size=page_size
            )
            rows = list(first)
            if total > page_size:
                last_page = (total + page_size - 1) // page_size
                tail, _ = await self._store.list_messages(
                    session_id=session.id, after_sequence=0, page=last_page, page_size=page_size
                )
                rows = list(tail)
        picked: list[tuple[str, str]] = []
        used = 0
        for item in reversed(rows[-CHAT_HISTORY_LIMIT:]):
            content = str(item.content or "")
            if not content:
                continue
            if picked and used + len(content) > CHAT_HISTORY_CHAR_BUDGET:
                break
            picked.append((item.sender, content))
            used += len(content)
        picked.reverse()
        return picked

    async def _run_chat(self, session: AgentSessionRecord, payload: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        message = str(payload.get("message") or "").strip()
        await self._set_phase(session, phase="generating", current_step="生成回复", progress=0.2)
        prompt = get_prompt("chat")
        plan = self._chat_plan(message)
        system_content = prompt.content + "\n\n## 本轮规划路由\n" + plan["directive"]
        preference_note = await self._load_preference_memory(session.user_id)
        if preference_note:
            system_content += "\n\n## 用户历史偏好\n" + preference_note
        if isinstance(session.work_id, int):
            system_content += (
                f"\n当前会话已绑定作品 work_id={session.work_id}，涉及作品详情、定价或匹配工具时默认使用该 work_id。"
            )
        history = await self._load_chat_history(session)
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_content}]
        for sender, content in history:
            role = {"user": "user", "agent": "assistant", "system": "system"}.get(sender, "user")
            messages.append({"role": role, "content": content})
        if message and (not messages or messages[-1].get("role") != "user" or messages[-1].get("content") != message):
            messages.append({"role": "user", "content": message})
        allowed_tools = list(plan["tools"])
        tool_specs = [
            {
                "type": "function",
                "function": {
                    "name": contract.name,
                    "description": contract.description,
                    "parameters": contract.parameters,
                },
            }
            for contract in (self._registry.contract(name) for name in allowed_tools)
        ]
        state: dict[str, Any] = {"token_usage": int(session.total_tokens or 0), "session_id": session.id}
        handlers = self._tool_handlers
        if handlers is None:  # pragma: no cover - 运行时必须注入处理器
            raise RuntimeError("运行时未注入工具处理器")
        tool_calls_used = 0
        assistant_text = ""
        degraded = False
        llm_error_message = "模型调用失败，请稍后重试。"
        observed_refs: set[str] = set()
        try:
            for _step in range(6):
                result = await handlers._chat_text(
                    messages,
                    session_id=session.id,
                    user_id=session.user_id,
                    tools=tool_specs,
                    tool_choice="auto",
                    temperature=0.2,
                    max_tokens=CHAT_STEP_MAX_TOKENS,
                )
                state["token_usage"] = int(state["token_usage"]) + handlers._usage_tokens(result)
                if not result.tool_calls:
                    assistant_text = (result.content or "").strip() or "暂未生成有效回复，请补充问题后重试。"
                    break
                remaining = 4 - tool_calls_used
                if remaining <= 0:
                    break
                # 先按本轮可执行的调用数截断，再写 assistant.tool_calls，保证与后续 role=tool 消息严格配对。
                calls = list(result.tool_calls)[:remaining]
                messages.append({"role": "assistant", "content": result.content or "", "tool_calls": calls})
                for call in calls:
                    function = call.get("function") or {}
                    name = function.get("name")
                    raw_args = function.get("arguments") or "{}"
                    call_id = call.get("id") or f"call_{tool_calls_used}"
                    tool_calls_used += 1
                    if name not in allowed_tools:
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "content": json.dumps({"error": "TOOL_NOT_ALLOWED"}, ensure_ascii=False),
                            }
                        )
                        continue
                    try:
                        arguments = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except (ValueError, TypeError):
                        arguments = {}
                    if not isinstance(arguments, dict):
                        arguments = {}
                    try:
                        output = await self._run_tool(session, state, name, arguments)
                        if name == "search_knowledge":
                            self._collect_knowledge_refs(output, observed_refs)
                        content_text = json.dumps(sanitize_summary(output), ensure_ascii=False)
                    except ToolError as exc:
                        content_text = json.dumps({"error": exc.code, "message": exc.message}, ensure_ascii=False)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": content_text[:CHAT_OBSERVATION_CHAR_LIMIT],
                        }
                    )
                if tool_calls_used >= 4:
                    break
            if not assistant_text:
                # 达到步骤/工具调用上限后，请求一次最终答复；需区分真实步数耗尽与模型调用异常。
                try:
                    final = await handlers._chat_text(
                        messages + [{"role": "user", "content": "请基于以上信息给出最终简洁回答。"}],
                        session_id=session.id,
                        user_id=session.user_id,
                        temperature=0.2,
                        max_tokens=CHAT_FINAL_MAX_TOKENS,
                    )
                    state["token_usage"] = int(state["token_usage"]) + handlers._usage_tokens(final)
                    assistant_text = (final.content or "").strip() or "已达到对话步骤上限，请缩小问题范围。"
                except LLMUnavailable as exc:
                    degraded = True
                    llm_error_message = str(exc)[:200]
                    assistant_text = "模型调用失败，暂时无法生成回答，请稍后重试。"
                except LLMBudgetExceeded:
                    raise
        except LLMBudgetExceeded as exc:
            message_text = str(exc) or "会话预算已达上限"
            await self._save_agent_message(session, f"预算熔断：{message_text}", sender="system")
            await self._set_phase(session, phase="failed", current_step="预算熔断", progress=0.5, status="failed")
            if self._publisher is not None:
                try:
                    await self._publisher.error(
                        session_id=session.id,
                        task_id=self._task_id(session),
                        status="failed",
                        phase="failed",
                        code=42901,
                        message=message_text[:500],
                        retryable=False,
                    )
                except Exception:  # noqa: BLE001
                    pass
            return {"status": "failed", "error": "BUDGET_EXCEEDED"}
        except LLMUnavailable as exc:
            degraded = True
            llm_error_message = str(exc)[:200]
            assistant_text = "模型调用失败，暂时无法生成回答，请稍后重试。"
        except ToolError as exc:
            assistant_text = f"查询未完成：{exc.message}"
        assistant_text, citation_blocked = self._guard_chat_citations(assistant_text, observed_refs)
        if citation_blocked:
            degraded = True
            llm_error_message = "CITATION_MISMATCH"
        elapsed = time.perf_counter() - started
        await self._save_agent_message(session, assistant_text)
        await self._set_phase(
            session,
            phase="completed",
            current_step="已完成",
            progress=1.0,
            status="completed",
            context_updates={
                "last_error": {"code": "LLM_UNAVAILABLE", "message": llm_error_message} if degraded else None
            },
        )
        await self._update_session(
            session,
            {
                "total_tokens": int(state.get("token_usage", 0)),
                "total_latency": round(float(session.total_latency or 0.0) + elapsed, 3),
            },
        )
        if self._publisher is not None:
            try:
                await self._publisher.completed(
                    session_id=session.id,
                    task_id=self._task_id(session),
                    work_id=session.work_id,
                    analysis_id=None,
                    draft_ids=[],
                    publish_record_id=None,
                    total_tokens=int(state.get("token_usage", 0)),
                    total_latency=round(elapsed, 3),
                )
            except Exception:  # noqa: BLE001
                pass
        return {"status": "completed", "degraded": degraded}
