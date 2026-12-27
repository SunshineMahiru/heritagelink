"""会话标题持久化与重命名的纯内存测试（不连接数据库、不调用模型）。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.agent import get_agent_service
from app.api.auth import get_current_principal
from app.core.config import Settings
from app.core.errors import ApiError
from app.db.agent_store import SqlAlchemyAgentStore
from app.main import create_app
from app.schemas.agent import AgentSessionCreateRequest
from app.services.agent import AgentService, AgentSessionRecord


def _principal(user_id: int = 1, role: str = "inheritor"):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _now() -> datetime:
    return datetime(2026, 12, 28, 4, 0, tzinfo=UTC)


class _FakeTitleStore:
    def __init__(self) -> None:
        self.sessions: dict[int, AgentSessionRecord] = {}
        self.messages: list[tuple[int, str, str]] = []
        self.title_updates: list[tuple[int, str]] = []
        self._next_id = 100

    async def create_session(
        self,
        *,
        user_id: int,
        work_id: int | None,
        session_type: str,
        status: str,
        phase: str,
        context: dict,
        current_step: str,
        prompt_version: str | None,
        now: datetime,
    ) -> AgentSessionRecord:
        self._next_id += 1
        rec = AgentSessionRecord(
            id=self._next_id,
            user_id=user_id,
            work_id=work_id,
            session_type=session_type,
            status=status,
            phase=phase,
            context=dict(context),
            current_step=current_step,
            prompt_version=prompt_version,
            created_at=now,
            updated_at=now,
        )
        self.sessions[rec.id] = rec
        return rec

    async def get_session(self, session_id: int) -> AgentSessionRecord | None:
        rec = self.sessions.get(session_id)
        return replace(rec, context=dict(rec.context)) if rec is not None else None

    async def add_message(
        self,
        *,
        session_id: int,
        sender: str,
        content: str,
        content_type: str = "text",
        now: datetime,
    ) -> None:
        self.messages.append((session_id, sender, content))

    async def update_session(self, session_id: int, changes: dict, *, now: datetime) -> AgentSessionRecord:
        current = self.sessions[session_id]
        merged = {**changes, "updated_at": now}
        updated = replace(current, **merged)
        self.sessions[session_id] = updated
        return updated

    async def update_session_title(self, session_id: int, title: str, *, now: datetime) -> AgentSessionRecord:
        current = self.sessions[session_id]
        self.title_updates.append((session_id, title))
        merged_context = {**current.context, "session_title": title}
        updated = replace(current, context=merged_context, updated_at=now)
        self.sessions[session_id] = updated
        return updated


class _NoopExecutor:
    async def run(self, *args, **kwargs):  # pragma: no cover - 调度被替身关闭，不会执行
        return None


def _make_service(store: _FakeTitleStore) -> AgentService:
    service = AgentService(store, _NoopExecutor(), background=True)
    service._schedule = lambda coro: coro.close()  # type: ignore[method-assign]
    return service


@pytest.mark.asyncio
async def test_chat_create_sets_server_side_summary_title_without_llm() -> None:
    store = _FakeTitleStore()
    service = _make_service(store)
    payload = AgentSessionCreateRequest(
        session_type="chat",
        message="请问一下，帮我介绍青花瓷和粉彩瓷在彩绘工艺上有什么区别？",
    )
    data = await service.create_session(_principal(), payload)
    assert isinstance(data["title"], str) and data["title"]
    assert "请问" not in data["title"]
    assert "帮我" not in data["title"]
    assert len(data["title"]) <= 17
    assert store.title_updates == []


@pytest.mark.asyncio
async def test_update_session_title_preserves_other_context_keys_and_owner_only() -> None:
    store = _FakeTitleStore()
    rec = AgentSessionRecord(
        id=501,
        user_id=1,
        work_id=None,
        session_type="chat",
        context={"role": "inheritor", "session_title": "自动标题", "other_key": "keep"},
    )
    store.sessions[501] = rec
    service = _make_service(store)

    data = await service.update_session_title(_principal(user_id=1), 501, "  手动自定义\n  标题 ")
    assert data["title"] == "手动自定义 标题"
    assert store.sessions[501].context["other_key"] == "keep"

    with pytest.raises(ApiError):
        await service.update_session_title(_principal(user_id=999), 501, "越权重命名")
    with pytest.raises(ApiError):
        await service.update_session_title(_principal(user_id=999, role="admin"), 501, "非本人管理员越权")


def test_store_sql_uses_atomic_jsonb_set_for_session_title() -> None:
    from contextlib import asynccontextmanager

    captured: dict = {}

    class _Stop(Exception):
        pass

    class _FakeSession:
        async def execute(self, query, params):
            captured["sql"] = str(query.text)
            captured["params"] = params
            raise _Stop()

    @asynccontextmanager
    async def _factory():
        yield _FakeSession()

    store = SqlAlchemyAgentStore.__new__(SqlAlchemyAgentStore)
    store._database = SimpleNamespace(session_factory=_factory)
    with pytest.raises(_Stop):
        import asyncio

        asyncio.run(store.update_session_title(7, "测试标题", now=_now()))

    sql = captured["sql"]
    assert "jsonb_set" in sql and "{session_title}" in sql
    assert "to_jsonb(CAST(:title AS text))" in sql and "RETURNING" in sql
    assert captured["params"]["title"] == "测试标题"


def test_patch_session_title_route_validation_and_auth() -> None:
    store = _FakeTitleStore()
    store.sessions[1] = AgentSessionRecord(
        id=1,
        user_id=1,
        work_id=None,
        session_type="chat",
        context={"session_title": "初始标题"},
    )
    service = _make_service(store)
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key="test-secret")
    app = create_app(settings)
    app.state.agent_service = service
    app.dependency_overrides[get_agent_service] = lambda: service
    app.dependency_overrides[get_current_principal] = lambda: _principal(user_id=1)

    with TestClient(app) as client:
        ok = client.patch("/api/v1/agent/sessions/1", json={"title": "青花与粉彩区别"})
        assert ok.status_code == 200
        body = ok.json().get("data", ok.json())
        assert body["title"] == "青花与粉彩区别"
        assert store.sessions[1].context["session_title"] == "青花与粉彩区别"

        # 项目统一错误约定：参数校验失败返回 HTTP 400
        assert client.patch("/api/v1/agent/sessions/1", json={"title": "abc", "status": "completed"}).status_code == 400
        assert client.patch("/api/v1/agent/sessions/1", json={"title": "   "}).status_code == 400
        assert client.patch("/api/v1/agent/sessions/1", json={"title": "长" * 61}).status_code == 400

        app.dependency_overrides[get_current_principal] = lambda: _principal(user_id=999)
        assert client.patch("/api/v1/agent/sessions/1", json={"title": "他人标题"}).status_code == 403
        app.dependency_overrides[get_current_principal] = lambda: _principal(user_id=1)
        assert client.get("/api/v1/agent/sessions/1").json().get("data", {})["title"] == "青花与粉彩区别"
