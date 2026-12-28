"""智能体会话软删除接口与存储语义测试（不依赖 PostgreSQL）。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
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
from app.services.agent import (
    AgentMessageRecord,
    AgentService,
    AgentSessionRecord,
    serialize_session,
)


def _principal(user_id: int = 1, role: str = "inheritor"):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _now() -> datetime:
    return datetime(2026, 12, 28, 10, 0, tzinfo=UTC)


class _SoftDeleteStore:
    """内存存储：按生产 SQL 语义模拟 JSONB 合并与软删除过滤。"""

    def __init__(self) -> None:
        self.sessions: dict[int, AgentSessionRecord] = {}
        self.messages: list[AgentMessageRecord] = []
        self._next_message_id = 1

    def seed_session(self, **overrides) -> AgentSessionRecord:
        defaults = {
            "id": 101,
            "user_id": 1,
            "work_id": None,
            "session_type": "chat",
            "status": "completed",
            "phase": "completed",
            "context": {"role": "inheritor", "session_title": "测试会话"},
            "current_step": "已完成",
            "progress": 1.0,
            "total_tokens": 32,
            "total_latency": 1.2,
            "created_at": _now(),
            "updated_at": _now(),
        }
        defaults.update(overrides)
        record = AgentSessionRecord(**defaults)
        self.sessions[record.id] = record
        return record

    def seed_message(self, session_id: int, content: str = "你好") -> AgentMessageRecord:
        record = AgentMessageRecord(
            id=self._next_message_id,
            session_id=session_id,
            sender="user",
            content=content,
            content_type="text",
            sequence=self._next_message_id,
            created_at=_now(),
        )
        self._next_message_id += 1
        self.messages.append(record)
        return record

    @staticmethod
    def _copy(record: AgentSessionRecord) -> AgentSessionRecord:
        return replace(record, context=dict(record.context or {}))

    @staticmethod
    def _deleted(record: AgentSessionRecord) -> bool:
        return bool((record.context or {}).get("deleted_at"))

    async def get_session(self, session_id: int) -> AgentSessionRecord | None:
        record = self.sessions.get(session_id)
        return self._copy(record) if record is not None else None

    async def list_sessions(self, query: dict) -> tuple[list[AgentSessionRecord], int]:
        rows = [
            self._copy(record)
            for record in self.sessions.values()
            if not self._deleted(record)
            and (query.get("user_id") is None or record.user_id == query["user_id"])
            and (not query.get("session_type") or record.session_type == query["session_type"])
            and (not query.get("status") or record.status == query["status"])
            and (query.get("work_id") is None or record.work_id == query["work_id"])
        ]
        rows.sort(key=lambda item: item.id, reverse=query.get("sort") != "created_at_asc")
        page = query["page"]
        page_size = query["page_size"]
        start = (page - 1) * page_size
        return rows[start : start + page_size], len(rows)

    async def add_message(
        self,
        *,
        session_id: int,
        sender: str,
        content: str,
        content_type: str = "text",
        now: datetime,
    ) -> AgentMessageRecord:
        record = AgentMessageRecord(
            id=len(self.messages) + 1,
            session_id=session_id,
            sender=sender,
            content=content,
            content_type=content_type,
            sequence=len([m for m in self.messages if m.session_id == session_id]) + 1,
            created_at=now,
        )
        self.messages.append(record)
        return record

    async def list_messages(
        self, *, session_id: int, after_sequence: int, page: int, page_size: int
    ) -> tuple[list[AgentMessageRecord], int]:
        rows = [
            message
            for message in self.messages
            if message.session_id == session_id and message.sequence > after_sequence
        ]
        start = (page - 1) * page_size
        return rows[start : start + page_size], len(rows)

    async def update_session(self, session_id: int, changes: dict, *, now: datetime) -> AgentSessionRecord:
        current = self.sessions[session_id]
        merged_context = dict(current.context or {})
        if "context" in changes:
            # 对应生产 SQL 的 JSONB 合并：只叠加补丁字段，不丢弃 deleted_at 等已有键。
            merged_context.update(changes["context"])
        updates = {key: value for key, value in changes.items() if key != "context"}
        updated = replace(current, **updates, context=merged_context, updated_at=now)
        self.sessions[session_id] = updated
        return self._copy(updated)

    async def update_session_title(self, session_id: int, title: str, *, now: datetime) -> AgentSessionRecord:
        current = self.sessions[session_id]
        context = dict(current.context or {})
        context["session_title"] = title
        updated = replace(current, context=context, updated_at=now)
        self.sessions[session_id] = updated
        return self._copy(updated)

    async def soft_delete_session(self, session_id: int, user_id: int, deleted_at_iso: str) -> bool:
        current = self.sessions.get(session_id)
        if current is None or current.user_id != user_id or self._deleted(current):
            return False
        context = dict(current.context or {})
        context["deleted_at"] = deleted_at_iso
        self.sessions[session_id] = replace(current, context=context, updated_at=_now())
        return True


class _NoopExecutor:
    async def run(self, *args, **kwargs):  # pragma: no cover - 测试中不调度后台执行
        return None

    async def resume(self, *args, **kwargs):  # pragma: no cover - 测试中不调度后台执行
        return None


def _make_service(store: _SoftDeleteStore) -> AgentService:
    service = AgentService(store, _NoopExecutor(), background=True)
    service._schedule = lambda coro: coro.close()  # type: ignore[method-assign]
    return service


def _client(service: AgentService, user_id: int = 1):
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key="test-secret")
    app = create_app(settings)
    app.state.agent_service = service
    app.dependency_overrides[get_agent_service] = lambda: service
    app.dependency_overrides[get_current_principal] = lambda: _principal(user_id=user_id)
    return app, TestClient(app)


def test_owner_soft_delete_hides_session_but_keeps_rows_and_messages() -> None:
    store = _SoftDeleteStore()
    store.seed_session(id=101, user_id=1, status="completed", phase="completed")
    store.seed_session(id=102, user_id=1, status="completed", phase="completed")
    store.seed_message(101, "历史消息")
    service = _make_service(store)
    app, client = _client(service, user_id=1)

    with client:
        listed = client.get("/api/v1/agent/sessions")
        assert listed.status_code == 200
        assert listed.json()["data"]["total"] == 2

        deleted = client.delete("/api/v1/agent/sessions/101")
        assert deleted.status_code == 200, deleted.text
        body = deleted.json()
        assert body["code"] == 0
        assert body["data"] == {"session_id": 101, "deleted": True}

        # 重复删除幂等：仍返回 200 与相同 data。
        again = client.delete("/api/v1/agent/sessions/101")
        assert again.status_code == 200
        assert again.json()["data"] == {"session_id": 101, "deleted": True}

        listed_after = client.get("/api/v1/agent/sessions")
        assert listed_after.status_code == 200
        assert listed_after.json()["data"]["total"] == 1
        assert [item["session_id"] for item in listed_after.json()["data"]["items"]] == [102]

        detail = client.get("/api/v1/agent/sessions/101")
        assert detail.status_code == 404
        assert detail.json()["code"] == 40401
        history = client.get("/api/v1/agent/sessions/101/messages")
        assert history.status_code == 404
        tools = client.get("/api/v1/agent/sessions/101/tool-calls")
        assert tools.status_code == 404

        sent = client.post(
            "/api/v1/agent/sessions/101/messages",
            json={"message": "还在吗"},
            headers={"Idempotency-Key": "soft-delete-msg-1"},
        )
        assert sent.status_code == 404
        assert sent.json()["code"] == 40401
        confirm = client.post(
            "/api/v1/agent/sessions/101/confirm",
            json={"action": "approve", "expected_phase": "reviewing"},
        )
        assert confirm.status_code == 404
        resumed = client.post(
            "/api/v1/agent/sessions/101/resume",
            headers={"Idempotency-Key": "soft-delete-resume-1"},
        )
        assert resumed.status_code == 404
        renamed = client.patch("/api/v1/agent/sessions/101", json={"title": "不能改名"})
        assert renamed.status_code == 404

    # 软删除只写标记：会话行与消息数据仍在，可审计。
    assert 101 in store.sessions
    assert store.sessions[101].context["deleted_at"]
    assert store.sessions[101].context["session_title"] == "测试会话"
    assert any(message.session_id == 101 and message.content == "历史消息" for message in store.messages)

    # 列表 SQL 过滤后，其它会话仍可见。
    remaining = client.get("/api/v1/agent/sessions/102")
    assert remaining.status_code == 200


@pytest.mark.asyncio
async def test_delete_rejects_non_owner_without_revealing_existence() -> None:
    store = _SoftDeleteStore()
    store.seed_session(id=201, user_id=2, status="completed", phase="completed")
    service = _make_service(store)

    with pytest.raises(ApiError) as exc:
        await service.delete_session(_principal(user_id=1), 201)
    assert exc.value.status_code == 404
    assert exc.value.code == 40401
    assert "deleted_at" not in store.sessions[201].context

    # 管理员也不能删除他人会话（接口契约：仅本人可删）。
    with pytest.raises(ApiError) as admin_exc:
        await service.delete_session(_principal(user_id=1, role="admin"), 201)
    assert admin_exc.value.status_code == 404
    assert "deleted_at" not in store.sessions[201].context


@pytest.mark.asyncio
async def test_delete_rejects_generating_session_but_allows_waiting_confirmation() -> None:
    store = _SoftDeleteStore()
    store.seed_session(id=301, user_id=1, status="active", phase="queued")
    store.seed_session(id=302, user_id=1, status="active", phase="analyzing")
    store.seed_session(id=303, user_id=1, status="active", phase="reviewing")
    store.seed_session(id=304, user_id=1, status="interrupted", phase="completed")
    service = _make_service(store)

    for session_id in (301, 302):
        with pytest.raises(ApiError) as exc:
            await service.delete_session(_principal(user_id=1), session_id)
        assert exc.value.status_code == 409
        assert exc.value.code == 40903
        assert exc.value.message == "会话正在生成回复，请稍后再删除"
        assert "deleted_at" not in store.sessions[session_id].context

    for session_id in (303, 304):
        data = await service.delete_session(_principal(user_id=1), session_id)
        assert data == {"session_id": session_id, "deleted": True}
        assert store.sessions[session_id].context["deleted_at"]


@pytest.mark.asyncio
async def test_repeated_delete_is_idempotent_even_after_soft_delete() -> None:
    store = _SoftDeleteStore()
    store.seed_session(id=401, user_id=1, status="completed", phase="completed")
    service = _make_service(store)

    first = await service.delete_session(_principal(user_id=1), 401)
    second = await service.delete_session(_principal(user_id=1), 401)
    assert first == second == {"session_id": 401, "deleted": True}
    # 不覆盖首次删除时间。
    first_deleted_at = store.sessions[401].context["deleted_at"]
    await service.delete_session(_principal(user_id=1), 401)
    assert store.sessions[401].context["deleted_at"] == first_deleted_at


def test_store_sql_uses_atomic_jsonb_set_and_filters_soft_deleted_rows() -> None:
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
        asyncio.run(store.soft_delete_session(7, 3, "2026-12-28T10:00:00Z"))

    sql = captured["sql"]
    assert "jsonb_set" in sql and "COALESCE(context, '{}'::jsonb)" in sql
    assert "'{deleted_at}'" in sql and "to_jsonb(CAST(:deleted_at AS text))" in sql
    assert "WHERE id = :session_id AND user_id = :user_id" in sql
    assert "(context->>'deleted_at') IS NULL" in sql and "RETURNING id" in sql
    assert captured["params"] == {
        "session_id": 7,
        "user_id": 3,
        "deleted_at": "2026-12-28T10:00:00Z",
    }


def test_store_list_sessions_applies_deleted_filter_to_count_and_rows() -> None:
    queries: list[str] = []

    class _Result:
        def scalar_one(self):
            return 0

        def mappings(self):
            return self

        def all(self):
            return []

    class _FakeSession:
        async def execute(self, query, params):
            queries.append(str(query.text))
            return _Result()

    @asynccontextmanager
    async def _factory():
        yield _FakeSession()

    store = SqlAlchemyAgentStore.__new__(SqlAlchemyAgentStore)
    store._database = SimpleNamespace(session_factory=_factory)
    rows, total = asyncio.run(
        store.list_sessions({"user_id": 3, "session_type": "chat", "status": "completed", "page": 1, "page_size": 20})
    )
    assert rows == [] and total == 0
    assert len(queries) == 2
    assert all("(context->>'deleted_at') IS NULL" in sql for sql in queries)
    assert all("user_id = :user_id" in sql for sql in queries)


def test_store_context_updates_use_jsonb_merge_so_deleted_marker_survives() -> None:
    queries: list[str] = []

    class _Stop(Exception):
        pass

    class _FakeSession:
        async def execute(self, query, params):
            queries.append(str(query.text))
            raise _Stop()

    @asynccontextmanager
    async def _factory():
        yield _FakeSession()

    store = SqlAlchemyAgentStore.__new__(SqlAlchemyAgentStore)
    store._database = SimpleNamespace(session_factory=_factory)
    with pytest.raises(_Stop):
        asyncio.run(store.update_session(7, {"context": {"confirmation_type": "pricing"}}, now=_now()))
    with pytest.raises(_Stop):
        asyncio.run(
            store.cas_update_session(
                7,
                expected_status="active",
                expected_phase="reviewing",
                changes={"context": {"confirmation_type": "pricing"}},
                now=_now(),
            )
        )

    assert len(queries) == 2
    for sql in queries:
        assert "COALESCE(context, '{}'::jsonb) || CAST(:context AS jsonb)" in sql
        assert "context = CAST(:context AS jsonb)" not in sql


def test_serialize_session_does_not_expose_soft_delete_marker() -> None:
    record = AgentSessionRecord(
        id=1,
        user_id=1,
        work_id=None,
        session_type="chat",
        context={"session_title": "标题", "deleted_at": "2026-12-28T10:00:00Z"},
    )
    assert "deleted_at" not in serialize_session(record)
