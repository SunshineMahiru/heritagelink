"""B-QA-03：接入真实 ``AgentService`` 状态机的 40903 冲突与无脏写入回归。

与 ``test_agent.py`` 的录制替身契约测试互补：这里不 mock 服务层，直接以内存 Store +
假执行器驱动生产 ``AgentService``，断言真实抛出/落库结果。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

_BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.errors import ApiError  # noqa: E402
from app.schemas.agent import AgentConfirmRequest, AgentMessageCreateRequest  # noqa: E402
from app.services.agent import AgentService  # noqa: E402
from tests.test_audit_remediation import InMemoryAgentStore, _DummyExecutor  # noqa: E402


def _principal(user_id: int = 1, role: str = "inheritor") -> SimpleNamespace:
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def test_confirm_rejects_when_no_pending_confirmation_with_40903() -> None:
    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzed")
        store.add_session(
            id=1,
            session_type="market_match",
            status="active",
            phase="searching",
            context={"role": "inheritor", "confirmation_type": "pricing"},
        )
        executor = _DummyExecutor()
        service = AgentService(store, executor, background=False)
        payload = AgentConfirmRequest(action="approve", expected_phase="confirming", needs_copywriting=False)
        try:
            await service.confirm(_principal(), 1, payload)
        except ApiError as exc:
            assert exc.status_code == 409 and exc.code == 40903
        else:  # pragma: no cover - 未按预期抛错时直接失败
            raise AssertionError("非确认阶段 confirm 应抛 40903")
        assert executor.calls == 0

    asyncio.run(scenario())


def test_confirm_expected_phase_mismatch_with_40903() -> None:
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
        service = AgentService(store, _DummyExecutor(), background=False)
        payload = AgentConfirmRequest(action="approve", expected_phase="reviewing", needs_copywriting=False)
        try:
            await service.confirm(_principal(), 1, payload)
        except ApiError as exc:
            assert exc.status_code == 409 and exc.code == 40903
        else:  # pragma: no cover
            raise AssertionError("expected_phase 不匹配应抛 40903")

    asyncio.run(scenario())


def test_confirm_concurrent_requests_only_one_advances_and_others_get_40903() -> None:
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
        payload = AgentConfirmRequest(action="approve", expected_phase="confirming", needs_copywriting=False)
        results = await asyncio.gather(
            *[service.confirm(_principal(), 1, payload) for _ in range(5)], return_exceptions=True
        )
        succeeded = [item for item in results if isinstance(item, dict)]
        conflicts = [item for item in results if isinstance(item, ApiError)]
        assert len(succeeded) == 1 and len(conflicts) == 4
        assert all(item.status_code == 409 and item.code == 40903 for item in conflicts)
        assert executor.calls == 1

    asyncio.run(scenario())


def test_send_message_rejected_phase_40903_leaves_no_dirty_message() -> None:
    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzed")
        # 1) completed 的非 chat 会话不可继续发消息
        store.add_session(
            id=1,
            session_type="analysis",
            status="completed",
            phase="completed",
            context={"role": "inheritor"},
            last_message_preview="上一条正常消息",
        )
        service = AgentService(store, _DummyExecutor(), background=False)
        message_payload = AgentMessageCreateRequest(message="不该落库的消息")
        for session_id in (1,):
            try:
                await service.send_message(_principal(), session_id, message_payload)
            except ApiError as exc:
                assert exc.status_code == 409 and exc.code == 40903
            else:  # pragma: no cover
                raise AssertionError("completed 会话发送消息应抛 40903")
        # 2) active 但阶段不支持自由消息
        store.add_session(
            id=2,
            session_type="analysis",
            status="active",
            phase="searching",
            context={"role": "inheritor"},
            last_message_preview=None,
        )
        try:
            await service.send_message(_principal(), 2, message_payload)
        except ApiError as exc:
            assert exc.status_code == 409 and exc.code == 40903
        else:  # pragma: no cover
            raise AssertionError("searching 阶段发送消息应抛 40903")
        # 3) expected_phase 不一致
        store.add_session(
            id=3,
            session_type="chat",
            status="active",
            phase="generating",
            context={"role": "inheritor"},
        )
        mismatch = AgentMessageCreateRequest(message="续聊", expected_phase="reviewing")
        try:
            await service.send_message(_principal(), 3, mismatch)
        except ApiError as exc:
            assert exc.status_code == 409 and exc.code == 40903
        else:  # pragma: no cover
            raise AssertionError("expected_phase 不一致应抛 40903")
        # 失败请求不得在消息表留下任何脏写入，也不得改写会话预览
        assert store.messages == []
        assert store.sessions[1].last_message_preview == "上一条正常消息"
        assert store.sessions[2].last_message_preview is None

    asyncio.run(scenario())


def test_resume_waiting_session_restores_phase_without_forcing_confirm() -> None:
    async def scenario() -> None:
        store = InMemoryAgentStore()
        store.add_work(status="analyzed")
        store.add_session(
            id=1,
            session_type="market_match",
            status="interrupted",
            phase="confirming",
            resumable_phase="confirming",
            context={
                "role": "inheritor",
                "confirmation_type": "pricing",
                "pending_interrupt": {"node": "confirming", "type": "pricing_confirmation"},
            },
        )
        executor = _DummyExecutor()
        service = AgentService(store, executor, background=False)
        resumed = await service.resume(_principal(), 1)
        assert resumed["status"] == "active" and resumed["phase"] == "confirming"
        assert store.sessions[1].status == "active" and store.sessions[1].phase == "confirming"
        assert store.sessions[1].resumable_phase is None
        # 等待人工输入的会话恢复后不自动向图执行器塞 "resume" 动作
        assert executor.calls == 0

        # 非 interrupted/paused 会话恢复应抛 40903
        try:
            await service.resume(_principal(), 1)
        except ApiError as exc:
            assert exc.status_code == 409 and exc.code == 40903
        else:  # pragma: no cover
            raise AssertionError("active 会话 resume 应抛 40903")

    asyncio.run(scenario())
