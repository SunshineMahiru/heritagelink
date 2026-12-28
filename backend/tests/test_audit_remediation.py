"""审计整改专项回归测试（不依赖 PostgreSQL / 真实模型服务）。"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.agent.handlers import AgentToolHandlers, LLMOutputInvalid
from app.agent.runtime import AgentRuntime
from app.agent.tools import ToolContext, ToolError, ToolRegistry
from app.core.errors import ApiError
from app.core.idempotency import IdempotencyRecord, IdempotencyService, InMemoryIdempotencyStore
from app.services.agent import (
    AgentMessageRecord,
    AgentService,
    AgentSessionRecord,
    AgentToolCallRecord,
    WorkAnalysisRecord,
    serialize_work_analysis,
)
from app.services.inference import HttpInferenceClient, InferenceError
from app.services.knowledge import KnowledgeChunk, KnowledgeService
from app.services.market import BuyerProfileRecord
from app.services.quota import TaskQuotaService
from app.services.tasks import TaskAttempt, TaskDeferred, TaskRecord, TaskRetryableError, TaskWorker
from app.services.works import WorkRecord

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


def _principal(user_id: int = 1, role: str = "inheritor") -> Any:
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _session(**overrides: Any) -> AgentSessionRecord:
    data: dict[str, Any] = {
        "id": 1,
        "user_id": 1,
        "work_id": 1,
        "session_type": "analysis",
        "status": "active",
        "phase": "queued",
        "context": {"role": "inheritor", "is_certified": True, "task_id": 7, "previous_work_status": "draft"},
        "current_step": "排队中",
        "progress": 0.0,
        "created_at": NOW,
        "updated_at": NOW,
    }
    data.update(overrides)
    return AgentSessionRecord(**data)


class InMemoryAgentStore:
    def __init__(self) -> None:
        self.sessions: dict[int, AgentSessionRecord] = {}
        self.messages: list[AgentMessageRecord] = []
        self.tool_calls: list[AgentToolCallRecord] = []
        self.confirmations: list[dict[str, Any]] = []
        self.analyses: dict[int, WorkAnalysisRecord] = {}
        self.works: dict[int, WorkRecord] = {}
        self._ids = 1

    def add_work(self, **overrides: Any) -> WorkRecord:
        data: dict[str, Any] = {
            "id": 1,
            "inheritor_id": 1,
            "inheritor_user_id": 1,
            "title": "青花分水瓷瓶",
            "craft_type": "ceramic",
            "sub_type": "blue_and_white",
            "status": "analyzing",
        }
        data.update(overrides)
        work = WorkRecord(**data)
        self.works[work.id] = work
        return work

    def add_session(self, **overrides: Any) -> AgentSessionRecord:
        session = _session(**overrides)
        self.sessions[session.id] = session
        return session

    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None:
        return (1, True)

    async def get_work(self, work_id: int) -> WorkRecord | None:
        return self.works.get(work_id)

    async def images_for_work(self, work_id: int) -> list[Any]:
        return []

    async def transition_work_status(
        self, *, work_id: int, expected_status: str, new_status: str, fields: dict[str, Any] | None = None
    ) -> WorkRecord:
        work = self.works[work_id]
        if work.status != expected_status:
            raise ApiError(409, 40903, "状态已变化")
        updated = replace(work, status=new_status, **(fields or {}))
        self.works[work_id] = updated
        return updated

    async def list_works(self, query: dict[str, Any]) -> tuple[list[WorkRecord], int]:
        return list(self.works.values()), len(self.works)

    async def images_for_works(self, work_ids: list[int]) -> dict[int, list[Any]]:
        return {}

    async def get_work_analysis(self, work_id: int) -> WorkAnalysisRecord | None:
        return self.analyses.get(work_id)

    async def save_work_analysis(self, record: WorkAnalysisRecord) -> WorkAnalysisRecord:
        saved = replace(record, id=len(self.analyses) + 1, created_at=NOW)
        self.analyses[record.work_id] = saved
        return saved

    async def create_session(self, **kwargs: Any) -> AgentSessionRecord:
        data = {k: kwargs[k] for k in ("user_id", "work_id", "session_type", "status", "phase", "context")}
        data.update(
            {
                "id": len(self.sessions) + 1,
                "current_step": kwargs.get("current_step"),
                "prompt_version": kwargs.get("prompt_version"),
                "created_at": kwargs.get("now", NOW),
                "updated_at": kwargs.get("now", NOW),
            }
        )
        session = AgentSessionRecord(**data)
        self.sessions[session.id] = session
        return self._copy(session)

    def _copy(self, record: AgentSessionRecord) -> AgentSessionRecord:
        return replace(record, context=dict(record.context or {}))

    async def get_session(self, session_id: int) -> AgentSessionRecord | None:
        session = self.sessions.get(session_id)
        return self._copy(session) if session else None

    async def update_session(self, session_id: int, changes: dict[str, Any], *, now: datetime) -> AgentSessionRecord:
        current = self.sessions[session_id]
        merged = {"context": dict(current.context or {})} if "context" in changes else {}
        merged.update(changes)
        updated = replace(current, **merged, updated_at=now)
        self.sessions[session_id] = updated
        return self._copy(updated)

    async def cas_update_session(
        self,
        session_id: int,
        *,
        expected_status: str,
        expected_phase: str,
        changes: dict[str, Any],
        now: datetime,
    ) -> AgentSessionRecord | None:
        await asyncio.sleep(0)
        current = self.sessions.get(session_id)
        if current is None or current.status != expected_status or current.phase != expected_phase:
            return None
        return await self.update_session(session_id, changes, now=now)

    async def update_session_title(self, session_id: int, title: str, *, now: datetime) -> AgentSessionRecord:
        context = dict(self.sessions[session_id].context or {})
        context["session_title"] = title
        return await self.update_session(session_id, {"context": context}, now=now)

    async def save_checkpoint(self, session_id: int, state: dict[str, Any]) -> None:
        context = dict(self.sessions[session_id].context or {})
        context["graph_state"] = json.loads(json.dumps(state, ensure_ascii=False, default=str))
        self.sessions[session_id] = replace(self.sessions[session_id], context=context)

    async def list_sessions(self, query: dict[str, Any]) -> tuple[list[AgentSessionRecord], int]:
        return list(self.sessions.values()), len(self.sessions)

    async def add_message(
        self, *, session_id: int, sender: str, content: str, content_type: str = "text", now: datetime
    ) -> AgentMessageRecord:
        seq = len([m for m in self.messages if m.session_id == session_id]) + 1
        record = AgentMessageRecord(
            id=len(self.messages) + 1,
            session_id=session_id,
            sender=sender,
            content=content,
            content_type=content_type,
            sequence=seq,
            created_at=now,
        )
        self.messages.append(record)
        return record

    async def list_messages(
        self, *, session_id: int, after_sequence: int, page: int, page_size: int
    ) -> tuple[list[AgentMessageRecord], int]:
        rows = sorted(
            [m for m in self.messages if m.session_id == session_id and m.sequence > after_sequence],
            key=lambda item: item.sequence,
        )
        start = (page - 1) * page_size
        return rows[start : start + page_size], len(rows)

    async def list_recent_messages(self, *, session_id: int, limit: int = 20) -> list[AgentMessageRecord]:
        rows = sorted([m for m in self.messages if m.session_id == session_id], key=lambda item: item.sequence)
        return rows[-limit:]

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
    ) -> AgentToolCallRecord:
        record = AgentToolCallRecord(
            id=len(self.tool_calls) + 1,
            session_id=session_id,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_output=tool_output,
            status=status,
            error_message=error_message,
            latency=latency,
            tokens_used=tokens_used,
            estimated_cost=estimated_cost,
            created_at=now,
        )
        self.tool_calls.append(record)
        return record

    async def update_tool_call_output(self, tool_call_id: int, patch: dict[str, Any]) -> None:
        for index, record in enumerate(self.tool_calls):
            if record.id == tool_call_id:
                merged = {**(record.tool_output or {}), **patch}
                self.tool_calls[index] = replace(record, tool_output=merged)

    async def list_tool_calls(
        self, *, session_id: int, tool_name: str | None, status: str | None, page: int, page_size: int
    ) -> tuple[list[AgentToolCallRecord], int]:
        rows = [c for c in self.tool_calls if c.session_id == session_id]
        return rows, len(rows)

    async def add_confirmation(self, **kwargs: Any) -> Any:
        record = SimpleNamespace(id=len(self.confirmations) + 1, **kwargs)
        self.confirmations.append(record)
        return record

    async def has_confirmation(self, session_id: int, confirmation_type: str, action: str) -> bool:
        return False

    async def get_latest_pricing_confirmation(self, work_id: int) -> dict[str, Any] | None:
        return None

    async def get_latest_analysis_session(self, work_id: int) -> AgentSessionRecord | None:
        rows = [s for s in self.sessions.values() if s.work_id == work_id and s.session_type == "analysis"]
        return max(rows, key=lambda item: item.id) if rows else None


class FakeTaskStore:
    def __init__(self) -> None:
        self.finalized: list[dict[str, Any]] = []

    async def finalize_resumed_task(
        self, task_id: int, now: datetime, *, succeeded: bool, error_code=None, error_message=None
    ) -> None:
        self.finalized.append({"task_id": task_id, "succeeded": succeeded, "error_code": error_code})


def _analysis_registry(*, low_confidence: bool = True, fail: bool = False) -> ToolRegistry:
    registry = ToolRegistry.with_default_contracts()

    async def analyze(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
        if fail:
            raise ToolError("MODEL_TIMEOUT", "模型推理超时", retryable=True)
        confidence = 0.42 if low_confidence else 0.92
        return {
            "analysis_version": "analysis-v1",
            "image_count": 1,
            "craft_type": "ceramic",
            "craft_confidence": confidence,
            "sub_type": "blue_and_white",
            "sub_confidence": confidence,
            "style_tags": [],
            "style_vector": None,
            "style_embedding_model": None,
            "style_embedding_version": None,
            "style_description": None,
            "visible_details": [],
            "complexity_score": 55.0,
            "quality_score": None,
            "grad_cam_urls": [],
            "vl_review": None,
            "uncertain_fields": ["craft_type", "sub_type"] if low_confidence else [],
            "degraded": False,
            "degradation_reasons": [],
            "model_versions": {"image_model": "efficientnet_b0_se-v4", "vl": "qwen3-vl-plus"},
            "inference_time": 0.2,
        }

    async def search(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
        items = [
            {
                "doc_id": 12,
                "chunk_id": 57,
                "chunk_index": 2,
                "title": "青花瓷分水技法",
                "content": "分水技法说明",
                "snippet": "分水技法说明",
                "source": "资料",
                "source_url": "https://example.com/12",
                "similarity": 0.8,
                "search_mode": "vector",
            }
        ]
        return {
            "results": items,
            "items": items,
            "total": 1,
            "degraded": False,
            "search_mode": "vector",
            "query_version": "vec-v1",
        }

    async def suggestions(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "suggestion_set_id": 0,
            "work_id": 1,
            "analysis_version": "analysis-v1",
            "suggestions": [
                {
                    "category": "技法",
                    "priority": "high",
                    "title": "控制分水层次",
                    "detail": "分水时逐层控制料水浓度。",
                    "reference": {
                        "doc_id": 12,
                        "chunk_id": 57,
                        "title": "青花瓷分水技法",
                        "source": "资料",
                    },
                }
            ],
            "limitations": [],
            "prompt_version": "v1",
            "model_version": "qwen-plus",
            "degraded": False,
            "token_usage": 10,
        }

    registry.register_handler("analyze_work_image", analyze)
    registry.register_handler("search_knowledge", search)
    registry.register_handler("generate_suggestions", suggestions)
    return registry


def test_low_confidence_waits_without_succeeding_then_confirms_to_full_report() -> None:
    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzing")
        store.add_session(id=1)
        task_store = FakeTaskStore()
        runtime = AgentRuntime(
            store,
            _analysis_registry(low_confidence=True),
            None,
            publish_store=None,
            market_service=None,
            task_store=task_store,
        )
        state = await runtime.run(1)
        assert state is not None and state["status"] == "waiting_input"
        session = await store.get_session(1)
        assert session is not None and session.phase == "waiting_craft_confirmation"
        assert store.works[1].status == "analyzing"
        assert store.analyses == {}
        analyze_call = next(call for call in store.tool_calls if call.tool_name == "analyze_work_image")
        assert "analysis_id" not in (analyze_call.tool_output or {})

        await runtime.resume(1, {"action": "confirm_craft", "craft_type": "ceramic", "sub_type": "blue_and_white"})
        assert store.sessions[1].status == "completed" and store.sessions[1].phase == "completed"
        assert store.works[1].status == "analyzed"
        analysis = store.analyses[1]
        assert analysis.suggestions and analysis.suggestions[0]["reference"]["chunk_id"] == 57
        assert analysis.model_version.startswith("efficientnet_b0_se-v4;")
        analyze_call = next(call for call in store.tool_calls if call.tool_name == "analyze_work_image")
        assert analyze_call.tool_output["analysis_id"] == analysis.id
        assert task_store.finalized[-1] == {"task_id": 7, "succeeded": True, "error_code": None}

    asyncio.run(scenario())


def test_reanalysis_failure_restores_analyzed_and_keeps_old_report() -> None:
    async def scenario() -> None:
        store = InMemoryAgentStore()
        old = WorkAnalysisRecord(
            id=3,
            work_id=1,
            task_id=None,
            analysis_version="analysis-v1",
            craft_type_pred="ceramic",
            craft_confidence=0.9,
            sub_type_pred="blue_and_white",
            sub_confidence=0.9,
            suggestions=[{"title": "旧建议"}],
            model_version="old",
        )
        store.analyses[1] = old
        store.add_work(status="analyzing")
        store.add_session(id=1, context={"role": "inheritor", "is_certified": True, "previous_work_status": "analyzed"})
        runtime = AgentRuntime(
            store,
            _analysis_registry(fail=True),
            None,
            publish_store=None,
            market_service=None,
        )
        state = await runtime.run(1)
        assert state is not None and state["status"] == "failed"
        assert store.works[1].status == "analyzed"
        assert store.analyses[1].suggestions == [{"title": "旧建议"}]

    asyncio.run(scenario())


def test_get_work_analysis_hidden_while_waiting_confirmation() -> None:
    from app.services.analysis import AnalysisService

    class _TaskLookup:
        pass

    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzing")
        store.add_session(id=1, phase="waiting_craft_confirmation", status="active")
        service = AnalysisService(store, None, _TaskLookup())
        with pytest.raises(ApiError) as exc_info:
            await service.get_work_analysis(_principal(), 1)
        assert exc_info.value.code == 40903

    asyncio.run(scenario())


def test_send_message_rejected_phase_leaves_no_dirty_message() -> None:
    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzed")
        store.add_session(id=1, session_type="market_match", status="active", phase="completed")
        service = AgentService(store, _DummyExecutor(), background=False)
        from app.schemas.agent import AgentMessageCreateRequest

        with pytest.raises(ApiError) as exc_info:
            await service.send_message(_principal(), 1, AgentMessageCreateRequest(message="不该落库"))
        assert exc_info.value.code == 40903
        assert store.messages == []
        assert store.sessions[1].last_message_preview is None

    asyncio.run(scenario())


class _DummyExecutor:
    def __init__(self, resume_result: dict[str, Any] | None = None) -> None:
        self.calls = 0
        self.resume_result = resume_result

    async def run(self, session_id: int, *, input_data: dict[str, Any] | None = None) -> None:
        self.calls += 1

    async def resume(self, session_id: int, human_input: dict[str, Any] | None) -> dict[str, Any] | None:
        self.calls += 1
        await asyncio.sleep(0.01)
        return self.resume_result or {"confirmation_id": 1, "confirmed_at": "2026-12-28T09:00:00Z"}


def test_confirm_concurrent_only_one_advances_state_machine() -> None:
    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzed")
        store.add_session(
            id=1,
            session_type="market_match",
            status="active",
            phase="confirming",
            context={"role": "inheritor", "confirmation_type": "pricing"},
        )
        executor = _DummyExecutor()
        service = AgentService(store, executor, background=False)
        from app.schemas.agent import AgentConfirmRequest

        payload = AgentConfirmRequest(action="approve", expected_phase="confirming", needs_copywriting=False)
        results = await asyncio.gather(
            *[service.confirm(_principal(), 1, payload) for _ in range(5)], return_exceptions=True
        )
        succeeded = [r for r in results if isinstance(r, dict)]
        conflicts = [r for r in results if isinstance(r, ApiError)]
        assert len(succeeded) == 1 and len(conflicts) == 4
        assert all(item.code == 40903 for item in conflicts)
        assert executor.calls == 1

    asyncio.run(scenario())


def test_interrupt_cancels_running_task_and_resume_keeps_waiting_state() -> None:
    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzed")
        store.add_session(
            id=1,
            session_type="analysis",
            status="active",
            phase="waiting_craft_confirmation",
            context={"role": "inheritor", "pending_interrupt": {"node": "waiting_craft_confirmation"}},
        )
        service = AgentService(store, _DummyExecutor(), background=False)
        interrupted = await service.interrupt(_principal(), 1)
        assert interrupted["status"] == "interrupted"
        resumed = await service.resume(_principal(), 1)
        assert resumed["status"] == "active"
        assert resumed["phase"] == "waiting_craft_confirmation"
        assert resumed["current_step"] == "已恢复，等待用户操作"

    asyncio.run(scenario())


def test_tool_output_schema_rejects_fake_analysis_id_and_propagates_degraded() -> None:
    async def scenario() -> None:
        registry = ToolRegistry.with_default_contracts()

        async def bad(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
            return {
                "analysis_version": "v1",
                "image_count": 1,
                "craft_type": "ceramic",
                "craft_confidence": 0.5,
                "analysis_id": 0,
            }

        registry.register_handler("analyze_work_image", bad)
        ctx = ToolContext(user_id=1, role="inheritor", is_certified=True)
        with pytest.raises(ToolError) as exc_info:
            await registry.execute("analyze_work_image", {"work_id": 1}, ctx)
        assert exc_info.value.code == "TOOL_OUTPUT_INVALID"

        async def degraded(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
            return {
                "results": [],
                "items": [],
                "total": 0,
                "degraded": True,
                "search_mode": "keyword",
                "query_version": "kw-v1",
            }

        registry.register_handler("search_knowledge", degraded)
        result = await registry.execute("search_knowledge", {"query": "青花"}, ctx)
        assert result.degraded is True

    asyncio.run(scenario())


def test_inference_error_mapping_distinguishes_timeout_allowlist_and_fetch() -> None:
    def client_for(status: int, body: dict[str, Any]) -> HttpInferenceClient:
        transport = httpx.MockTransport(lambda request: httpx.Response(status, json=body))
        return HttpInferenceClient(base_url="http://inference", transport=transport)

    async def scenario() -> None:
        with pytest.raises(InferenceError) as timeout:
            await client_for(504, {"error": {"code": "MODEL_TIMEOUT", "message": "超时"}}).predict(
                work_id=1, images=[{"image_id": 1, "url": "http://x/1.png", "is_primary": True}]
            )
        assert timeout.value.code == "MODEL_TIMEOUT" and timeout.value.retryable is True

        with pytest.raises(InferenceError) as denied:
            await client_for(400, {"error": {"code": "IMAGE_SOURCE_NOT_ALLOWED", "message": "白名单"}}).predict(
                work_id=1, images=[{"image_id": 1, "url": "http://x/1.png", "is_primary": True}]
            )
        assert denied.value.code == "IMAGE_SOURCE_NOT_ALLOWED" and denied.value.retryable is False

        with pytest.raises(InferenceError) as fetch:
            await client_for(400, {"error": {"code": "IMAGE_FETCH_FAILED", "message": "拉图失败"}}).predict(
                work_id=1, images=[{"image_id": 1, "url": "http://x/1.png", "is_primary": True}]
            )
        assert fetch.value.code == "IMAGE_FETCH_FAILED" and fetch.value.retryable is True

    asyncio.run(scenario())


def test_quota_reserve_limits_concurrent_creations_to_three() -> None:
    async def scenario() -> None:
        from app.core.rate_limit import InMemoryRateLimiter

        quota = TaskQuotaService(InMemoryRateLimiter(), active_counter=lambda user_id: _zero())

        async def attempt() -> Any:
            try:
                token = await quota.reserve(1)
                return ("ok", token)
            except ApiError as exc:
                return exc.code

        results = await asyncio.gather(*[attempt() for _ in range(10)])
        ok_tokens = [item[1] for item in results if isinstance(item, tuple)]
        assert len(ok_tokens) == 3
        assert results.count(40903) == 7
        await quota.release(ok_tokens[0])
        extra = await quota.reserve(1)
        assert isinstance(extra, str)
        await quota.commit(extra)
        await quota.release(extra)
        for token in ok_tokens[1:]:
            await quota.release(token)

    asyncio.run(scenario())


async def _zero() -> int:
    return 0


def test_quota_followup_messages_do_not_consume_task_quota() -> None:
    class _Quota:
        def __init__(self) -> None:
            self.check_calls = 0
            self.record_calls = 0

        async def check(self, user_id: int) -> None:
            self.check_calls += 1

        async def record(self, user_id: int) -> None:
            self.record_calls += 1

    async def scenario() -> None:
        quota = _Quota()
        store = InMemoryAgentStore()
        store.add_session(
            id=1, session_type="chat", status="completed", phase="completed", context={"role": "inheritor"}
        )
        service = AgentService(store, _DummyExecutor(), background=False, quota=quota)
        from app.schemas.agent import AgentMessageCreateRequest

        await service.send_message(_principal(), 1, AgentMessageCreateRequest(message="继续追问"))
        assert quota.check_calls == 0 and quota.record_calls == 0

    asyncio.run(scenario())


def test_knowledge_chinese_keyword_diversity_and_embedding_version_guard() -> None:
    class _Store:
        def __init__(self) -> None:
            self.chunks = [
                KnowledgeChunk(
                    doc_id=index,
                    parent_doc_id=10 if index <= 4 else 20,
                    title="青花瓷分水技法" if index != 5 else "苏绣劈丝技法",
                    content="青花瓷分水通过控制料水浓度形成浓淡层次" if index != 5 else "苏绣劈丝需均匀细密",
                    craft_type="ceramic" if index != 5 else "embroidery",
                    sub_type="blue_and_white" if index != 5 else "su_xiu",
                    doc_type="technique",
                    source="资料",
                    source_url="https://example.com",
                    collected_at=NOW,
                    chunk_index=index,
                )
                for index in range(1, 7)
            ]

        async def list_chunks(self, *, craft_type, sub_type, doc_type, limit):
            return [c for c in self.chunks if craft_type is None or c.craft_type == craft_type][:limit]

        async def vector_search(self, *, embedding, craft_type, sub_type, doc_type, top_k, min_similarity=0.0):
            return []

        async def get_doc(self, doc_id: int):
            return None

        async def embedding_signature(self):
            return ("BAAI/bge-base-zh-v1.5", "bge-base-zh-v1.5")

    async def scenario() -> None:
        store = _Store()
        service = KnowledgeService(store, embedder=None)
        result = await service.search(object(), query="青花瓷分水如何控制墨色浓淡", craft_type="ceramic", top_k=5)
        assert result["degraded"] is True and result["search_mode"] == "keyword"
        assert result["items"], "无空格中文问句在关键词降级下必须能召回"
        parents = [item["parent_doc_id"] for item in result["items"]]
        assert parents.count(10) <= 2, "同一父文档最多保留 2 条"
        for item in result["items"]:
            assert item["doc_id"] == item["parent_doc_id"]
            assert item["chunk_id"] != item["doc_id"] or item["chunk_id"] is not None

        class _MismatchEmbedder:
            model = "BAAI/bge-base-zh-v1.5"
            model_version = "other-version-v2"

            async def embed_query(self, text: str) -> list[float]:
                return [0.1] * 768

        mismatch = KnowledgeService(store, embedder=_MismatchEmbedder())
        with pytest.raises(ApiError) as exc_info:
            await mismatch.search(object(), query="青花瓷分水", craft_type="ceramic")
        assert exc_info.value.code == 50003

    asyncio.run(scenario())


def test_suggestion_validation_requires_exact_parent_and_chunk_pair() -> None:
    knowledge = [{"doc_id": 12, "chunk_id": 57, "title": "青花瓷分水技法", "snippet": "片段", "source": "资料"}]
    base = {
        "category": "技法",
        "priority": "high",
        "title": "控制分水",
        "detail": "逐层控制料水浓度。",
    }
    ok = AgentToolHandlers._validate_suggestions(
        {"suggestions": [{**base, "reference": {"doc_id": 12, "chunk_id": 57}}]}, knowledge
    )
    assert ok[0]["reference"]["doc_id"] == 12 and ok[0]["reference"]["chunk_id"] == 57

    for bad_ref in (
        {"doc_id": 12, "chunk_id": 99},  # 池外幻觉分块
        {"doc_id": 13, "chunk_id": 57},  # 父文档错配
        {"doc_id": 12},  # 缺少 chunk_id
    ):
        with pytest.raises(LLMOutputInvalid):
            AgentToolHandlers._validate_suggestions({"suggestions": [{**base, "reference": bad_ref}]}, knowledge)


def test_idempotency_release_allows_immediate_retry_same_key() -> None:
    async def scenario() -> None:
        store = InMemoryIdempotencyStore()
        store._records[("1", "POST", "/x", "k")] = IdempotencyRecord(
            user_id=1, method="POST", route="/x", idempotency_key="k", request_hash="h"
        )
        service = IdempotencyService(store)
        await service.release(user_id=1, method="POST", route="/x", key="k")
        assert await store.get(1, "POST", "/x", "k") is None

    asyncio.run(scenario())


def test_worker_heartbeat_keeps_lease_and_retryable_error_retries() -> None:
    class _TaskStore:
        def __init__(self) -> None:
            self.tasks: dict[int, TaskRecord] = {}
            self.attempts: list[TaskAttempt] = []
            self.heartbeats = 0

        async def create_task(self, **kwargs: Any) -> TaskRecord:
            task = TaskRecord(
                id=1,
                task_type=kwargs["task_type"],
                status="queued",
                requester_id=kwargs["requester_id"],
                payload=kwargs["payload"],
                max_attempts=kwargs["max_attempts"],
                available_at=kwargs["now"],
            )
            self.tasks[1] = task
            return task

        async def get_task(self, task_id: int):
            return self.tasks.get(task_id)

        async def claim_next(self, worker_id: str, now: datetime, lease_seconds: int):
            task = self.tasks.get(1)
            if task is None or task.status != "queued" or (task.available_at and task.available_at > now):
                return None
            updated = replace(
                task,
                status="running",
                worker_id=worker_id,
                attempt_count=task.attempt_count + 1,
                lease_expires_at=now + timedelta(seconds=lease_seconds),
                heartbeat_at=now,
                started_at=task.started_at or now,
            )
            self.tasks[1] = updated
            self.attempts.append(
                TaskAttempt(
                    task_id=1, attempt_no=updated.attempt_count, worker_id=worker_id, status="running", started_at=now
                )
            )
            return updated

        async def heartbeat(self, task_id: int, worker_id: str, now: datetime, lease_seconds: int) -> bool:
            task = self.tasks.get(task_id)
            if task is None or task.worker_id != worker_id or task.status != "running":
                return False
            self.heartbeats += 1
            self.tasks[task_id] = replace(
                task, heartbeat_at=now, lease_expires_at=now + timedelta(seconds=lease_seconds)
            )
            return True

        async def recover_expired(self, now: datetime) -> int:
            task = self.tasks[1]
            if task.status == "running" and task.lease_expires_at and task.lease_expires_at < now:
                self.tasks[1] = replace(task, status="queued")
                return 1
            return 0

        async def mark_attempt_failed(
            self, task_id: int, worker_id: str, now: datetime, *, error_code: str, error_message: str, retry_at
        ):
            task = self.tasks[task_id]
            for attempt in self.attempts:
                if attempt.task_id == task_id and attempt.status == "running":
                    attempt.status = "failed"
                    attempt.error_code = error_code
            self.tasks[task_id] = replace(task, status="queued", available_at=retry_at, worker_id=None)
            return self.tasks[task_id]

        async def mark_failed(
            self, task_id: int, worker_id: str, now: datetime, *, error_code: str, error_message: str
        ):
            task = self.tasks[task_id]
            self.tasks[task_id] = replace(task, status="failed", error_code=error_code, finished_at=now)
            return self.tasks[task_id]

        async def mark_succeeded(self, task_id: int, worker_id: str, now: datetime):
            task = self.tasks[task_id]
            self.tasks[task_id] = replace(task, status="succeeded", finished_at=now)
            for attempt in self.attempts:
                if attempt.task_id == task_id and attempt.status == "running":
                    attempt.status = "succeeded"
            return self.tasks[task_id]

        async def mark_waiting(self, task_id: int, worker_id: str, now: datetime, *, phase: str, reason: str):
            task = self.tasks[task_id]
            self.tasks[task_id] = replace(task, status="waiting", error_code=reason, error_message=phase)
            return self.tasks[task_id]

        async def attempts_for(self, task_id: int):
            return [a for a in self.attempts if a.task_id == task_id]

    async def scenario() -> None:
        store = _TaskStore()

        def clock() -> datetime:
            return datetime.now(UTC)

        await store.create_task(
            requester_id=1,
            task_type="demo",
            payload={},
            resource_type=None,
            resource_id=None,
            idempotency_key=None,
            max_attempts=3,
            now=clock(),
        )
        attempts = {"count": 0}
        finished = asyncio.Event()

        async def handler(task: TaskRecord):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise TaskRetryableError("MODEL_TIMEOUT", "模型超时")
            finished.set()
            return {"ok": True}

        worker = TaskWorker(
            store, {"demo": handler}, lease_seconds=1, retry_base_seconds=1, heartbeat_seconds=0.05, clock=clock
        )
        first = await worker.run_once()
        assert first is not None and first.status == "queued" and first.attempt_count == 1
        await asyncio.sleep(1.1)
        second = await worker.run_once()
        assert second is not None and second.status == "succeeded" and second.attempt_count == 2
        assert finished.is_set()

        # 长任务心跳：租约 0.3s，handler 0.45s，期间 recover 不应重新入队
        store.tasks.clear()
        store.attempts.clear()
        await store.create_task(
            requester_id=1,
            task_type="long",
            payload={},
            resource_type=None,
            resource_id=None,
            idempotency_key=None,
            max_attempts=3,
            now=clock(),
        )

        async def long_handler(task: TaskRecord):
            await asyncio.sleep(0.45)
            return {"ok": True}

        worker2 = TaskWorker(store, {"long": long_handler}, lease_seconds=0.3, heartbeat_seconds=0.05, clock=clock)
        running = asyncio.create_task(worker2.run_once())
        await asyncio.sleep(0.2)
        recovered = await store.recover_expired(clock())
        await running
        assert recovered == 0
        assert store.heartbeats >= 2
        assert store.tasks[1].status == "succeeded"

        # 挂起任务：handler 返回 TaskDeferred 不得标记成功
        async def deferred_handler(task: TaskRecord):
            return TaskDeferred(phase="waiting_craft_confirmation")

        worker3 = TaskWorker(
            store,
            {"wait": deferred_handler},
            lease_seconds=1,
            clock=clock,
        )
        store.tasks.clear()
        await store.create_task(
            requester_id=1,
            task_type="wait",
            payload={},
            resource_type=None,
            resource_id=None,
            idempotency_key=None,
            max_attempts=3,
            now=clock(),
        )
        waiting = await worker3.run_once()
        assert waiting is not None and waiting.status == "waiting"

    asyncio.run(scenario())


def test_market_agent_handler_uses_average_suitability_and_real_match_set() -> None:
    class _Market:
        async def compute_and_save_matches(self, work_id: int) -> dict[str, Any]:
            return {"match_set_id": 88, "work_id": work_id}

        async def list_matches(
            self, principal: Any, *, work_id: int, page: int = 1, page_size: int = 20
        ) -> dict[str, Any]:
            return {
                "items": [
                    {
                        "match_id": 88,
                        "buyer": {"buyer_id": 1, "display_name": "甲", "buyer_type": "brand"},
                        "match_score": 0.8,
                        "match_reason": "a",
                    },
                    {
                        "match_id": 89,
                        "buyer": {"buyer_id": 2, "display_name": "乙", "buyer_type": "brand"},
                        "match_score": 0.4,
                        "match_reason": "b",
                    },
                ],
                "total": 2,
            }

    class _AgentData:
        async def get_work_analysis(self, work_id: int) -> Any:
            return SimpleNamespace(analysis_version="analysis-v1")

    class _Works:
        async def get_work(self, work_id: int) -> WorkRecord:
            return WorkRecord(
                id=1, inheritor_id=1, inheritor_user_id=1, title="t", craft_type="ceramic", status="analyzed"
            )

    async def scenario() -> None:
        handlers = AgentToolHandlers(
            works=_Works(),
            market=_Market(),
            knowledge=SimpleNamespace(),
            inference=SimpleNamespace(),
            llm=None,
            agent_data=_AgentData(),
            publish_data=SimpleNamespace(),
            publish=None,
        )
        result = await handlers.match_buyers(
            ToolContext(user_id=1, role="inheritor", is_certified=True), {"work_id": 1}
        )
        assert result["match_set_id"] == 88
        assert result["channels"][0]["suitability"] == 0.6  # 平均 0.6，而不是最大 0.8
        assert result["degraded"] is False

    asyncio.run(scenario())


def test_pricing_snapshot_passthrough_matches_service_snapshot() -> None:
    class _Market:
        async def create_pricing(self, principal: Any, payload: Any) -> dict[str, Any]:
            return {
                "pricing_id": 5,
                "work_id": 1,
                "currency": "CNY",
                "material_cost": "100.00",
                "hours_spent": 10.0,
                "hourly_rate": "20.00",
                "suggested_min": "351.00",
                "suggested_max": "429.00",
                "suggested_price": "390.00",
                "pricing_logic": "logic",
                "factors": [],
                "limitations": [],
                "input_snapshot": {
                    "work_id": 1,
                    "complexity_score": 55,
                    "market_median": "350.00",
                    "formula_version": "pricing-v1",
                },
                "cost_target": "390.00",
                "formula_version": "pricing-v1",
                "pricing_version": "pricing-v1",
                "data_deadline": "2026-12-14",
                "disclaimer": "d",
            }

    async def scenario() -> None:
        handlers = AgentToolHandlers(
            works=SimpleNamespace(),
            market=_Market(),
            knowledge=SimpleNamespace(),
            inference=SimpleNamespace(),
            llm=None,
            agent_data=SimpleNamespace(),
            publish_data=SimpleNamespace(),
            publish=None,
        )
        result = await handlers.calculate_pricing(
            ToolContext(user_id=1, role="inheritor", is_certified=True),
            {"work_id": 1, "material_cost": 100, "hours_spent": 10, "hourly_rate": 20},
        )
        assert result["input_snapshot"]["market_median"] == "350.00"
        assert result["input_snapshot"]["complexity_score"] == 55
        assert result["cost_target"] == "390.00"

    asyncio.run(scenario())


def test_chat_work_id_injection_latest_history_and_tool_call_pairing() -> None:
    class _FakeLLMResult:
        def __init__(
            self, content: str = "", tool_calls: list[dict[str, Any]] | None = None, model: str = "fake"
        ) -> None:
            self.content = content
            self.tool_calls = tool_calls or []
            self.model = model
            self.provider = "fake"
            self.usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
            self.estimated_cost = 0.0
            self.price_version = "test"

    class _Handlers:
        def __init__(self) -> None:
            self.seen_messages: list[list[dict[str, Any]]] = []

        async def _chat_text(self, messages: list[dict[str, Any]], **kwargs: Any) -> _FakeLLMResult:
            self.seen_messages.append([dict(m) for m in messages])
            if len(self.seen_messages) == 1:
                calls = [
                    {
                        "id": f"c{i}",
                        "function": {"name": "search_knowledge", "arguments": json.dumps({"query": f"青花{i}"})},
                    }
                    for i in range(5)
                ]
                return _FakeLLMResult(tool_calls=calls)
            return _FakeLLMResult(content="最终回答")

        @staticmethod
        def _usage_tokens(result: Any) -> int:
            return 2

    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzed")
        store.add_session(
            id=1, session_type="chat", status="active", phase="generating", work_id=1, context={"role": "inheritor"}
        )
        for index in range(60):
            sender = "user" if index % 2 == 0 else "agent"
            content = f"历史消息{index}" + ("暗号X" if index == 54 else "")
            store.messages.append(
                AgentMessageRecord(
                    id=index + 1, session_id=1, sender=sender, content=content, sequence=index + 1, created_at=NOW
                )
            )
        store.messages.append(
            AgentMessageRecord(id=99, session_id=1, sender="user", content="问题", sequence=61, created_at=NOW)
        )
        registry = ToolRegistry.with_default_contracts()

        async def search(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
            return {
                "results": [],
                "items": [],
                "total": 0,
                "degraded": False,
                "search_mode": "vector",
                "query_version": "vec-v1",
            }

        registry.register_handler("search_knowledge", search)
        handlers = _Handlers()
        runtime = AgentRuntime(
            store,
            registry,
            None,
            publish_store=None,
            market_service=None,
            handlers=handlers,  # type: ignore[arg-type]
        )
        result = await runtime.run(1, input_data={"message": "问题"})
        assert result is not None and result["status"] == "completed"
        first_messages = handlers.seen_messages[0]
        assert "work_id=1" in first_messages[0]["content"]
        contents = "\n".join(str(m.get("content") or "") for m in first_messages)
        assert "暗号X" in contents, "超过 50 条的会话仍须读到最近消息"
        assert "历史消息0" not in contents, "旧的早起消息应被预算裁剪"
        # 唯一一次工具回合最多执行 4 个调用，且 assistant.tool_calls 与 role=tool 严格配对
        assistant = next(m for m in handlers.seen_messages[1] if m.get("role") == "assistant" and "tool_calls" in m)
        tool_ids = [c["id"] for c in assistant["tool_calls"]]
        tool_results = [m["tool_call_id"] for m in handlers.seen_messages[1] if m.get("role") == "tool"]
        assert len(assistant["tool_calls"]) == 4
        assert tool_results == tool_ids

    asyncio.run(scenario())


def test_vector_search_threshold_and_same_parent_diversity() -> None:
    class _Store:
        def __init__(self) -> None:
            self.rows = [
                KnowledgeChunk(
                    doc_id=index,
                    parent_doc_id=10 if index <= 4 else 20,
                    title="青花分水",
                    content="正文",
                    craft_type="ceramic",
                    sub_type="blue_and_white",
                    doc_type="technique",
                    source="资料",
                    source_url="https://example.com",
                    collected_at=NOW,
                    chunk_index=index,
                    similarity=0.8 - index * 0.05,
                )
                for index in range(1, 6)
            ]

        async def vector_search(self, *, embedding, craft_type, sub_type, doc_type, top_k, min_similarity=0.0):
            return [c for c in self.rows if c.similarity >= min_similarity][:top_k]

        async def list_chunks(self, **kwargs: Any):
            return []

        async def get_doc(self, doc_id: int):
            return None

    class _Embedder:
        async def embed_query(self, text: str) -> list[float]:
            return [0.1] * 768

    async def scenario() -> None:
        service = KnowledgeService(_Store(), embedder=_Embedder())
        result = await service.search(object(), query="青花分水", craft_type="ceramic", top_k=5)
        parents = [item["parent_doc_id"] for item in result["items"]]
        assert parents.count(10) == 2, "同一父文档最多保留 2 条"
        assert 20 in parents

        store = _Store()
        for row in store.rows:
            row.similarity = 0.1
        low = KnowledgeService(store, embedder=_Embedder())
        empty = await low.search(object(), query="今天天气怎么样", craft_type="ceramic", top_k=5)
        assert empty["items"] == []

    asyncio.run(scenario())


def test_work_detail_does_not_forge_confirmed_pricing() -> None:
    class _AgentData:
        def __init__(self, confirmation: dict[str, Any] | None) -> None:
            self.confirmation = confirmation

        async def get_latest_pricing_confirmation(self, work_id: int) -> dict[str, Any] | None:
            return self.confirmation

        async def get_work_analysis(self, work_id: int) -> Any:
            return None

    class _Works:
        async def get_work(self, work_id: int) -> WorkRecord:
            return WorkRecord(
                id=1,
                inheritor_id=1,
                inheritor_user_id=1,
                title="t",
                craft_type="ceramic",
                status="analyzed",
                price_min=Decimal("100"),
                price_max=Decimal("200"),
                updated_at=NOW + timedelta(hours=3),
            )

        async def images_for_work(self, work_id: int) -> list[Any]:
            return []

    async def scenario() -> None:
        basic = AgentToolHandlers(
            works=_Works(),
            market=SimpleNamespace(),
            knowledge=SimpleNamespace(),
            inference=SimpleNamespace(),
            llm=None,
            agent_data=_AgentData(None),
            publish_data=SimpleNamespace(),
            publish=None,
        )
        result = await basic.get_work_detail(
            ToolContext(user_id=1, role="inheritor", is_certified=True), {"work_id": 1}
        )
        assert "confirmed_pricing" not in result

        confirmed_at = NOW - timedelta(days=1)
        with_confirmation = AgentToolHandlers(
            works=_Works(),
            market=SimpleNamespace(),
            knowledge=SimpleNamespace(),
            inference=SimpleNamespace(),
            llm=None,
            agent_data=_AgentData(
                {
                    "id": 9,
                    "pricing_id": 5,
                    "work_id": 1,
                    "price_min": "120.00",
                    "price_max": "180.00",
                    "confirmed_at": confirmed_at,
                }
            ),
            publish_data=SimpleNamespace(),
            publish=None,
        )
        result = await with_confirmation.get_work_detail(
            ToolContext(user_id=1, role="inheritor", is_certified=True), {"work_id": 1}
        )
        assert result["confirmed_pricing"]["confirmed_at"] != result["updated_at"]
        assert result["confirmed_pricing"]["confirmed_at"] == "2026-12-27T09:00:00Z"

    asyncio.run(scenario())


def test_chat_citation_guard_blocks_fabricated_reference() -> None:
    text, blocked = AgentRuntime._guard_chat_citations(
        "根据资料（doc_id: KC-2023-EMB-089，chunk_id: 3）记载。", {"85", "2123"}
    )
    assert blocked is True
    assert "已拦截" in text and "KC-2023-EMB-089" not in text

    safe, blocked_safe = AgentRuntime._guard_chat_citations(
        "根据《青花瓷分水技法》（doc_id: 85，chunk_id: 2123）记载。", {"85", "2123"}
    )
    assert blocked_safe is False and safe.startswith("根据")


def test_knowledge_hybrid_merges_keyword_candidate_and_reranks() -> None:
    class _Store:
        def __init__(self) -> None:
            self.vector_rows = [
                KnowledgeChunk(
                    doc_id=1,
                    parent_doc_id=10,
                    title="陶瓷历史综述",
                    content="青花瓷是中国瓷器代表品种之一，历史悠久。",
                    craft_type="ceramic",
                    sub_type="blue_and_white",
                    doc_type="history",
                    source="资料",
                    source_url="https://example.com/1",
                    collected_at=NOW,
                    chunk_index=0,
                    similarity=0.55,
                )
            ]
            self.keyword_rows = [
                KnowledgeChunk(
                    doc_id=2,
                    parent_doc_id=20,
                    title="青花瓷分水技法详解",
                    content="青花瓷分水技法通过控制料水浓淡形成层次。",
                    craft_type="ceramic",
                    sub_type="blue_and_white",
                    doc_type="technique",
                    source="资料",
                    source_url="https://example.com/2",
                    collected_at=NOW,
                    chunk_index=1,
                )
            ]

        async def vector_search(self, *, embedding, craft_type, sub_type, doc_type, top_k, min_similarity=0.0):
            return self.vector_rows

        async def keyword_search(self, *, query, terms, craft_type, sub_type, doc_type, limit):
            return self.keyword_rows

        async def list_chunks(self, **kwargs: Any):
            return []

        async def get_doc(self, doc_id: int):
            return None

    class _Embedder:
        model = "BAAI/bge-base-zh-v1.5"
        model_version = "bge-base-zh-v1.5"

        async def embed_query(self, text: str) -> list[float]:
            return [0.1] * 768

    async def scenario() -> None:
        service = KnowledgeService(_Store(), embedder=_Embedder())
        result = await service.search(object(), query="青花瓷分水技法", craft_type="ceramic", top_k=3)
        assert result["degraded"] is False
        doc_ids = [item["doc_id"] for item in result["items"]]
        assert 10 in doc_ids and 20 in doc_ids
        assert doc_ids[0] == 20, "题名与正文高度匹配的关键词候选应被重排到前面"

    asyncio.run(scenario())


def test_pricing_simulate_recomputes_without_persisting() -> None:
    from app.schemas.market import PricingRequest
    from app.services.market import MarketService
    from tests.test_market import InMemoryMarketStore, _principal, _six_seeds

    async def scenario() -> None:
        store = InMemoryMarketStore(seeds=_six_seeds())
        service = MarketService(store, clock=lambda: NOW)
        payload = PricingRequest(work_id=1, material_cost="100", hours_spent=10, hourly_rate="20", complexity_score=50)
        simulated = await service.simulate_pricing(_principal(), payload)
        assert simulated["simulated"] is True and simulated["saved"] is False
        assert simulated["pricing_id"] is None
        assert simulated["suggested_price"] == "390.00"
        assert store.pricings == {}
        created = await service.create_pricing(_principal(), payload)
        assert created["suggested_price"] == simulated["suggested_price"]
        assert created["input_snapshot"] == simulated["input_snapshot"]
        assert len(store.pricings) == 1

    asyncio.run(scenario())


def test_chat_tool_pruning_and_suggestion_banned_claims() -> None:
    assert AgentRuntime._select_chat_tools("帮我看看我的作品状态") == ["get_work_detail", "list_inheritor_works"]
    assert AgentRuntime._select_chat_tools("青花瓷分水技法是什么") == ["search_knowledge"]
    assert AgentRuntime._select_chat_tools("你好") == [
        "search_knowledge",
        "get_work_detail",
        "list_inheritor_works",
    ]
    knowledge = [{"doc_id": 12, "chunk_id": 57, "title": "青花瓷分水技法", "snippet": "片段", "source": "资料"}]
    with pytest.raises(LLMOutputInvalid):
        AgentToolHandlers._validate_suggestions(
            {
                "suggestions": [
                    {
                        "category": "技法",
                        "priority": "high",
                        "title": "保证成交的建议",
                        "detail": "按此修改保证成交。",
                        "reference": {"doc_id": 12, "chunk_id": 57},
                    }
                ]
            },
            knowledge,
        )


def test_chat_plan_routes_policy_question_to_knowledge_search() -> None:
    plan = AgentRuntime._chat_plan("国家级非遗代表性项目名录是如何分类的？")
    assert plan["intent"] == "knowledge"
    assert plan["tools"] == ["search_knowledge"]
    assert "必须先调用 search_knowledge" in plan["directive"]

    work_plan = AgentRuntime._chat_plan("帮我看看作品 2 现在是什么状态")
    assert work_plan["intent"] == "work"
    assert work_plan["tools"] == ["get_work_detail", "list_inheritor_works"]

    both = AgentRuntime._chat_plan("我作品 2 用的青花分水技法有什么特点")
    assert both["intent"] == "knowledge_and_work"
    assert set(both["tools"]) == {"search_knowledge", "get_work_detail", "list_inheritor_works"}

    general = AgentRuntime._chat_plan("你好")
    assert general["intent"] == "general"
    assert "仍须先检索知识库" in general["directive"]


def test_preference_memory_format_and_toggle() -> None:
    prefs = {
        "copy_tone": "warm",
        "material_cost": "120.00",
        "hours_spent": "8.00",
        "hourly_rate": "35.00",
        "craft_type": "ceramic",
        "sub_type": "blue_and_white",
        "style_tags": ["classic", "minimal"],
    }
    note = AgentRuntime._format_preferences(prefs)
    assert "warm" in note and "blue_and_white" in note and "classic" in note
    assert AgentRuntime._format_preferences({}) == ""

    class _Store:
        async def get_user_preferences(self, user_id: int) -> dict[str, Any]:
            assert user_id == 7
            return {"copy_tone": "warm"}

    async def scenario() -> None:
        enabled = AgentRuntime(
            _Store(),
            registry=None,  # type: ignore[arg-type]
            publisher=None,
            publish_store=None,
            market_service=None,
            preference_memory_enabled=True,
        )
        disabled = AgentRuntime(
            _Store(),
            registry=None,  # type: ignore[arg-type]
            publisher=None,
            publish_store=None,
            market_service=None,
            preference_memory_enabled=False,
        )
        assert "warm" in await enabled._load_preference_memory(7)
        assert await disabled._load_preference_memory(7) == ""

    asyncio.run(scenario())


def test_unified_evidence_envelope_in_analysis_pricing_and_matches() -> None:
    from app.services.evidence import build_evidence
    from app.services.market import MarketService
    from tests.test_market import InMemoryMarketStore, _principal, _six_seeds

    record = WorkAnalysisRecord(
        id=5,
        work_id=1,
        task_id=1,
        analysis_version="analysis-v1",
        craft_type_pred="ceramic",
        craft_confidence=0.9,
        sub_type_pred="blue_and_white",
        sub_confidence=0.85,
        style_tags=[{"code": "classic", "confidence": 0.7}],
        visible_details=["青花纹饰"],
        complexity_score=62.0,
        quality_score=88.0,
        grad_cam_urls=["/api/v1/files/derived/gradcam/a.png"],
        vl_review={"is_degraded": False},
        suggestions=[
            {
                "category": "技法",
                "priority": "high",
                "title": "建议",
                "detail": "内容",
                "reference": {"doc_id": 12, "chunk_id": 57, "title": "青花分水", "source": "资料"},
            }
        ],
        model_version="efficientnet_b0_se-v5;glm-4v-flash;deepseek",
    )
    serialized = serialize_work_analysis(record)
    assert set(serialized["evidence"]) == {"image_evidence", "knowledge_evidence", "rule_evidence"}
    assert serialized["evidence"]["image_evidence"]["grad_cam_urls"] == ["/api/v1/files/derived/gradcam/a.png"]
    assert serialized["evidence"]["knowledge_evidence"] == [
        {"doc_id": 12, "chunk_id": 57, "title": "青花分水", "source": "资料"}
    ]
    assert serialized["evidence"]["rule_evidence"]["style_vector_ref"] is None
    assert build_evidence() == {"image_evidence": None, "knowledge_evidence": [], "rule_evidence": None}

    async def scenario() -> None:
        store = InMemoryMarketStore(seeds=_six_seeds())
        service = MarketService(store, clock=lambda: NOW)
        from app.schemas.market import PricingRequest

        pricing = await service.simulate_pricing(
            _principal(),
            PricingRequest(work_id=1, material_cost="100", hours_spent=10, hourly_rate="20", complexity_score=50),
        )
        assert pricing["evidence"]["rule_evidence"]["formula_version"] == "pricing-v1"
        assert pricing["evidence"]["rule_evidence"]["pricing_logic"]
        store.buyers = [
            BuyerProfileRecord(
                buyer_id=10,
                buyer_type="collector",
                company_name="收藏家甲",
                interested_crafts=["ceramic"],
                budget_min=Decimal("100"),
                budget_max=Decimal("1000"),
            )
        ]
        page = await service.list_matches(_principal(), work_id=1)
        assert page["items"][0]["evidence"]["rule_evidence"]["match_reason"]

    asyncio.run(scenario())
