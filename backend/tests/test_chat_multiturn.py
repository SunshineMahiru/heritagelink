"""通用对话 chat 多轮追问单元测试（不依赖 pgserver、不调用真实 LLM）。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from app.agent.handlers import AgentToolHandlers
from app.agent.runtime import AgentRuntime
from app.agent.tools import ToolRegistry
from app.core.errors import ApiError
from app.llm.gateway import LLMResult
from app.schemas.agent import AgentMessageCreateRequest
from app.services.agent import AgentMessageRecord, AgentService, AgentSessionRecord


def _now() -> datetime:
    return datetime(2026, 12, 27, 10, 0, 0, tzinfo=UTC)


def _principal(user_id: int = 7, role: str = "inheritor") -> Any:
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


class _FakeChatStore:
    """内存会话与消息存储；按不可变副本更新，模拟数据库重新读取语义。"""

    def __init__(self) -> None:
        self.sessions: dict[int, AgentSessionRecord] = {}
        self.messages: list[AgentMessageRecord] = []
        self._next_msg_id = 1

    def seed_session(self, **kwargs: Any) -> AgentSessionRecord:
        defaults: dict[str, Any] = {
            "id": len(self.sessions) + 1,
            "user_id": 7,
            "work_id": None,
            "session_type": "chat",
            "status": "active",
            "phase": "queued",
            "context": {"role": "inheritor"},
            "current_step": "排队中",
            "progress": 0.0,
            "total_tokens": 0,
            "total_latency": 0.0,
            "created_at": _now(),
            "updated_at": _now(),
        }
        defaults.update(kwargs)
        record = AgentSessionRecord(**defaults)
        self.sessions[record.id] = record
        return record

    async def get_session(self, session_id: int) -> AgentSessionRecord | None:
        rec = self.sessions.get(session_id)
        return replace(rec, context=dict(rec.context)) if rec is not None else None

    async def update_session(
        self, session_id: int, updates: dict[str, Any], now: datetime | None = None
    ) -> AgentSessionRecord:
        current = self.sessions[session_id]
        merged = {**updates, "updated_at": now or _now()}
        updated = replace(current, **merged)
        self.sessions[session_id] = updated
        return replace(updated, context=dict(updated.context))

    async def add_message(
        self,
        session_id: int,
        sender: str,
        content: str,
        content_type: str,
        now: datetime | None = None,
    ) -> AgentMessageRecord:
        seq = sum(1 for m in self.messages if m.session_id == session_id) + 1
        rec = AgentMessageRecord(
            id=self._next_msg_id,
            session_id=session_id,
            sender=sender,
            content=content,
            content_type=content_type,
            sequence=seq,
            created_at=now or _now(),
        )
        self._next_msg_id += 1
        self.messages.append(rec)
        return rec

    async def list_messages(
        self,
        session_id: int,
        after_sequence: int = 0,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[AgentMessageRecord], int]:
        rows = sorted(
            (m for m in self.messages if m.session_id == session_id and m.sequence > after_sequence),
            key=lambda m: m.sequence,
        )
        start = (page - 1) * page_size
        return rows[start : start + page_size], len(rows)


class _FakeExecutor:
    def __init__(self) -> None:
        self.calls: list[tuple[int, dict[str, Any] | None]] = []

    async def run(self, session_id: int, *, input_data: dict[str, Any] | None = None) -> None:
        self.calls.append((session_id, input_data))


def _service_with_captured_schedule(store: _FakeChatStore) -> tuple[AgentService, list[Any]]:
    service = AgentService(store, _FakeExecutor(), background=True, quota=None)
    scheduled: list[Any] = []

    def capture(coro: Any) -> None:
        scheduled.append(coro)

    service._schedule = capture  # type: ignore[method-assign]
    return service, scheduled


def _close_scheduled(scheduled: list[Any]) -> None:
    for coro in scheduled:
        coro.close()


def test_chat_completed_can_send_followup_reactivates_session() -> None:
    store = _FakeChatStore()
    session = store.seed_session(session_type="chat", status="completed", phase="completed", progress=1.0)
    service, scheduled = _service_with_captured_schedule(store)

    async def scenario() -> None:
        result = await service.send_message(
            _principal(), session.id, AgentMessageCreateRequest(message="  继续追问青花分水  ")
        )
        assert result["session"]["status"] == "active"
        assert result["session"]["phase"] == "generating"
        assert result["session"]["current_step"] == "生成回复"
        assert result["session"]["progress"] == 0.0
        assert result["message"]["content"] == "继续追问青花分水"
        assert result["message"]["sender"] == "user"
        assert len(scheduled) == 1
        saved = store.sessions[session.id]
        assert saved.status == "active" and saved.phase == "generating" and saved.progress == 0.0

    try:
        asyncio.run(scenario())
    finally:
        _close_scheduled(scheduled)


@pytest.mark.parametrize("status", ["failed", "paused", "interrupted"])
def test_chat_non_active_non_completed_statuses_still_raise_40903(status: str) -> None:
    store = _FakeChatStore()
    session = store.seed_session(
        session_type="chat", status=status, phase="failed" if status == "failed" else "reviewing"
    )
    service, scheduled = _service_with_captured_schedule(store)

    async def scenario() -> None:
        with pytest.raises(ApiError) as exc_info:
            await service.send_message(_principal(), session.id, AgentMessageCreateRequest(message="不应受理"))
        assert exc_info.value.status_code == 409
        assert exc_info.value.code == 40903
        assert len(scheduled) == 0

    try:
        asyncio.run(scenario())
    finally:
        _close_scheduled(scheduled)


@pytest.mark.parametrize("session_type", ["analysis", "market_match", "copywriting"])
def test_non_chat_completed_send_message_still_raises_40903(session_type: str) -> None:
    store = _FakeChatStore()
    session = store.seed_session(
        session_type=session_type, work_id=3, status="completed", phase="completed", progress=1.0
    )
    service, scheduled = _service_with_captured_schedule(store)

    async def scenario() -> None:
        with pytest.raises(ApiError) as exc_info:
            await service.send_message(_principal(), session.id, AgentMessageCreateRequest(message="非chat完成态追问"))
        assert exc_info.value.status_code == 409
        assert exc_info.value.code == 40903
        assert len(scheduled) == 0

    try:
        asyncio.run(scenario())
    finally:
        _close_scheduled(scheduled)


class _FakeChatLLMHandlers:
    """只实现 _run_chat 用到的 _chat_text 与 _usage_tokens，记录每次传给模型的完整消息列表。"""

    def __init__(self, replies: list[str], token_counts: list[int]) -> None:
        self._replies = list(replies)
        self._tokens = list(token_counts)
        self.seen_messages: list[list[dict[str, Any]]] = []

    async def _chat_text(self, messages: list[dict[str, Any]], **kwargs: Any) -> LLMResult:
        self.seen_messages.append([dict(m) for m in messages])
        content = self._replies.pop(0)
        tokens = self._tokens.pop(0)
        return LLMResult(
            content=content,
            model="fake-qwen",
            finish_reason="stop",
            usage={"total_tokens": tokens},
            estimated_cost=0.0,
            provider="fake",
            price_version="test",
        )

    def _usage_tokens(self, result: LLMResult) -> int:
        return AgentToolHandlers._usage_tokens(result)


class _RuntimeExecutor:
    def __init__(self, runtime: AgentRuntime) -> None:
        self._runtime = runtime

    async def run(self, session_id: int, *, input_data: dict[str, Any] | None = None) -> None:
        await self._runtime.run(session_id, input_data=input_data)


def test_chat_multiturn_preserves_history_and_accumulates_tokens() -> None:
    store = _FakeChatStore()
    session = store.seed_session(session_type="chat", status="active", phase="queued", total_tokens=0)
    llm_handlers = _FakeChatLLMHandlers(
        replies=["第一答：分水清晰", "第二答：粉彩柔和"],
        token_counts=[120, 300],
    )
    runtime = AgentRuntime(
        store,
        ToolRegistry.with_default_contracts(),
        None,
        publish_store=None,
        market_service=None,
        handlers=llm_handlers,
    )
    service = AgentService(store, _RuntimeExecutor(runtime), background=True, quota=None)

    async def scenario() -> None:
        first = await service.send_message(
            _principal(), session.id, AgentMessageCreateRequest(message="第一问：青花分水")
        )
        assert first["session"]["status"] == "active"
        await service.drain()
        after_first = store.sessions[session.id]
        assert after_first.status == "completed" and after_first.phase == "completed"
        assert after_first.total_tokens == 120

        second = await service.send_message(
            _principal(), session.id, AgentMessageCreateRequest(message="第二问：粉彩区别")
        )
        assert second["session"]["status"] == "active"
        assert second["session"]["phase"] == "generating"
        assert second["session"]["current_step"] == "生成回复"
        assert second["session"]["progress"] == 0.0
        await service.drain()

        after_second = store.sessions[session.id]
        assert after_second.status == "completed" and after_second.phase == "completed"
        assert after_second.total_tokens == 420  # 120 + 300，不重置为 300

        assert len(llm_handlers.seen_messages) == 2
        second_call_messages = llm_handlers.seen_messages[1]
        tail = [(m["role"], m["content"]) for m in second_call_messages[-3:]]
        assert tail == [
            ("user", "第一问：青花分水"),
            ("assistant", "第一答：分水清晰"),
            ("user", "第二问：粉彩区别"),
        ]
        assert sum(1 for m in second_call_messages if m["role"] == "user" and m["content"] == "第二问：粉彩区别") == 1

        dialogue = [m.content for m in store.messages if m.session_id == session.id and m.sender in {"user", "agent"}]
        assert dialogue == ["第一问：青花分水", "第一答：分水清晰", "第二问：粉彩区别", "第二答：粉彩柔和"]

    asyncio.run(scenario())


def test_non_chat_active_send_message_logic_unchanged() -> None:
    async def scenario() -> None:
        # 1) active 但不在可输入定价/确认阶段：仍按原逻辑抛 40903，且不调度新任务
        store1 = _FakeChatStore()
        s1 = store1.seed_session(
            session_type="market_match", work_id=5, status="active", phase="queued", context={"role": "inheritor"}
        )
        svc1, scheduled1 = _service_with_captured_schedule(store1)
        try:
            with pytest.raises(ApiError) as exc_info:
                await svc1.send_message(_principal(), s1.id, AgentMessageCreateRequest(message="普通补充"))
            assert exc_info.value.code == 40903
            assert len(scheduled1) == 0
        finally:
            _close_scheduled(scheduled1)

        # 2) active 且处于 waiting_pricing_inputs：仍走原定价输入解析与 phase=pricing 分支，不走 chat generating
        store2 = _FakeChatStore()
        s2 = store2.seed_session(
            session_type="market_match",
            work_id=5,
            status="active",
            phase="waiting_pricing_inputs",
            context={"role": "inheritor"},
        )
        svc2, scheduled2 = _service_with_captured_schedule(store2)
        try:
            result = await svc2.send_message(
                _principal(), s2.id, AgentMessageCreateRequest(message='{"material_cost":"120","hours_spent":8}')
            )
            assert result["session"]["status"] == "active"
            assert result["session"]["phase"] == "pricing"
            assert result["session"]["current_step"] == "计算定价建议"
            assert result["session"]["progress"] == 0.55
            assert len(scheduled2) == 1
        finally:
            _close_scheduled(scheduled2)

    asyncio.run(scenario())
