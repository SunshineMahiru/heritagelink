"""WebSocket 一次性票据服务（P3-11，接口规范 12.1）。

- 票据为至少 128 位熵的随机串，有效期固定 60 秒，绑定用户、频道类型与资源 ID；
- 握手成功即消费（GETDEL 原子读取并删除），重连必须重新申请；
- 浏览器不得把长期 Access Token 放在 URL 查询参数中，本服务只接受票据。
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Protocol

from app.core.errors import ApiError

TICKET_TTL_SECONDS = 60
CHANNEL_TYPES = ("agent_session", "analysis_task")
ENDED_SESSION_STATUSES = frozenset({"completed", "failed"})
ENDED_TASK_STATUSES = frozenset({"succeeded", "failed"})


@dataclass(frozen=True)
class SessionBrief:
    id: int
    user_id: int
    work_id: int | None
    status: str
    phase: str
    current_step: str | None
    progress: float
    total_tokens: int = 0
    total_latency: float = 0.0
    task_id: int | None = None


@dataclass(frozen=True)
class TaskBrief:
    id: int
    requester_id: int
    status: str
    session_id: int | None
    work_id: int | None = None
    phase: str = "analyzing"
    current_step: str | None = None
    progress: float = 0.0


class TicketRecord:
    __slots__ = ("ticket", "user_id", "channel_type", "resource_id", "expires_at")

    def __init__(self, *, ticket: str, user_id: int, channel_type: str, resource_id: int, expires_at: float) -> None:
        self.ticket = ticket
        self.user_id = user_id
        self.channel_type = channel_type
        self.resource_id = resource_id
        self.expires_at = expires_at

    def to_json(self) -> str:
        return json.dumps(
            {
                "user_id": self.user_id,
                "channel_type": self.channel_type,
                "resource_id": self.resource_id,
                "expires_at": self.expires_at,
            },
            separators=(",", ":"),
        )


class TicketStore(Protocol):
    async def save(self, record: TicketRecord, ttl_seconds: int) -> None: ...

    async def consume(self, ticket: str) -> TicketRecord | None: ...


class InMemoryTicketStore:
    def __init__(self, *, clock: Any | None = None) -> None:
        self._clock = clock or time.time
        self._tickets: dict[str, TicketRecord] = {}

    async def save(self, record: TicketRecord, ttl_seconds: int) -> None:
        self._tickets[record.ticket] = record

    async def consume(self, ticket: str) -> TicketRecord | None:
        record = self._tickets.pop(ticket, None)
        if record is None or record.expires_at < self._clock():
            return None
        return record


class RedisTicketStore:
    KEY_PREFIX = "hl:ws:ticket:"

    def __init__(self, redis_url: str, *, clock: Any | None = None) -> None:
        self._redis_url = redis_url
        self._client = None
        self._clock = clock or time.time

    def _get_client(self):
        if self._client is None:
            from redis.asyncio import Redis

            self._client = Redis.from_url(self._redis_url, decode_responses=True)
        return self._client

    async def save(self, record: TicketRecord, ttl_seconds: int) -> None:
        client = self._get_client()
        await client.set(self.KEY_PREFIX + record.ticket, record.to_json(), ex=max(1, ttl_seconds))

    async def consume(self, ticket: str) -> TicketRecord | None:
        client = self._get_client()
        raw = await client.getdel(self.KEY_PREFIX + ticket)
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if float(data.get("expires_at", 0)) < self._clock():
            return None
        return TicketRecord(
            ticket=ticket,
            user_id=int(data["user_id"]),
            channel_type=str(data["channel_type"]),
            resource_id=int(data["resource_id"]),
            expires_at=float(data["expires_at"]),
        )


def build_ticket_store(redis_url: str | None) -> TicketStore:
    return RedisTicketStore(redis_url) if redis_url else InMemoryTicketStore()


class SessionLookup(Protocol):
    async def get_session(self, session_id: int) -> SessionBrief | None: ...

    async def get_task(self, task_id: int) -> TaskBrief | None: ...


class SqlAlchemyWsLookup:
    """票据签发与断线快照所需的会话/任务只读查询。"""

    def __init__(self, database: Any) -> None:
        self._database = database

    async def get_session(self, session_id: int) -> SessionBrief | None:
        from sqlalchemy import text

        query = text(
            "SELECT id, user_id, work_id, status, phase, current_step, progress, total_tokens, total_latency, context "
            "FROM agent_sessions WHERE id = :session_id"
        )
        async with self._database.session_factory() as client:
            row = (await client.execute(query, {"session_id": session_id})).mappings().one_or_none()
        if row is None:
            return None
        context = row.get("context") or {}
        task_id = context.get("task_id") if isinstance(context, dict) else None
        return SessionBrief(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            work_id=row["work_id"],
            status=str(row["status"]),
            phase=str(row["phase"]),
            current_step=row["current_step"],
            progress=float(row["progress"] or 0),
            total_tokens=int(row["total_tokens"] or 0),
            total_latency=float(row["total_latency"] or 0),
            task_id=int(task_id) if isinstance(task_id, int) else None,
        )

    async def get_task(self, task_id: int) -> TaskBrief | None:
        from sqlalchemy import text

        query = text(
            "SELECT id, requester_id, status, payload, resource_type, resource_id, "
            "COALESCE((payload->>'progress')::numeric, 0) AS progress, "
            "payload->>'current_step' AS current_step_hint "
            "FROM async_tasks WHERE id = :task_id"
        )
        async with self._database.session_factory() as client:
            row = (await client.execute(query, {"task_id": task_id})).mappings().one_or_none()
        if row is None:
            return None
        payload = row.get("payload") or {}
        session_id = payload.get("session_id") if isinstance(payload, dict) else None
        status = str(row["status"])
        phase = {"succeeded": "completed", "failed": "failed", "queued": "queued", "running": "analyzing"}.get(
            status, "analyzing"
        )
        work_id = payload.get("work_id") if isinstance(payload, dict) else None
        return TaskBrief(
            id=int(row["id"]),
            requester_id=int(row["requester_id"]),
            status=status,
            session_id=int(session_id) if isinstance(session_id, int) else None,
            work_id=int(work_id) if isinstance(work_id, int) else row.get("resource_id"),
            phase=phase,
            current_step=row.get("current_step_hint"),
            progress=float(row["progress"] or 0),
        )


class WsTicketService:
    def __init__(
        self,
        store: TicketStore,
        lookup: SessionLookup,
        *,
        app_base_url: str = "http://localhost:8000",
        clock: Any | None = None,
    ) -> None:
        self._store = store
        self._lookup = lookup
        self._app_base_url = app_base_url.rstrip("/")
        self._clock = clock or time.time

    def _websocket_url(self, channel_type: str, resource_id: int) -> str:
        base = self._app_base_url
        if base.startswith("https://"):
            base = "wss://" + base[len("https://") :]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://") :]
        suffix = "agent" if channel_type == "agent_session" else "tasks"
        return f"{base}/api/v1/ws/{suffix}/{resource_id}"

    async def create_ticket(self, principal: Any, *, channel_type: str, resource_id: int) -> dict[str, Any]:
        if channel_type not in CHANNEL_TYPES:
            raise ApiError(400, 40001, "频道类型不合法")
        if channel_type == "agent_session":
            brief = await self._lookup.get_session(resource_id)
            if brief is None:
                raise ApiError(404, 40401, "资源不存在")
            self._check_owner(principal, brief.user_id)
            if brief.status in ENDED_SESSION_STATUSES:
                raise ApiError(409, 40903, "会话已结束，不允许重连")
        else:
            task = await self._lookup.get_task(resource_id)
            if task is None:
                raise ApiError(404, 40401, "资源不存在")
            self._check_owner(principal, task.requester_id)
            if task.status in ENDED_TASK_STATUSES:
                raise ApiError(409, 40903, "任务已结束，不允许重连")
        ticket = secrets.token_urlsafe(32)
        expires_at = self._clock() + TICKET_TTL_SECONDS
        await self._store.save(
            TicketRecord(
                ticket=ticket,
                user_id=principal.user.id,
                channel_type=channel_type,
                resource_id=resource_id,
                expires_at=expires_at,
            ),
            TICKET_TTL_SECONDS,
        )
        return {
            "ticket": ticket,
            "expires_in": TICKET_TTL_SECONDS,
            "websocket_url": self._websocket_url(channel_type, resource_id),
        }

    @staticmethod
    def _check_owner(principal: Any, owner_user_id: int) -> None:
        if principal.user.role != "admin" and principal.user.id != owner_user_id:
            raise ApiError(403, 40303, "不是资源所有者或参与者")

    async def consume_ticket(self, ticket: str | None) -> TicketRecord | None:
        if not ticket:
            return None
        return await self._store.consume(ticket)

    def check_binding(self, record: TicketRecord, *, channel_type: str, resource_id: int) -> bool:
        return record.channel_type == channel_type and record.resource_id == resource_id
