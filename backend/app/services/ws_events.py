"""WebSocket 事件总线与五类事件发布（P3-11，接口规范第 12 节）。

- 事件按频道（``agent:{session_id}`` / ``task:{task_id}``）分配从 1 递增的 ``sequence``；
- 单进程测试使用内存列表；配置 Redis 时事件列表与序号存于 Redis（最多保留最近 500 条），
  并通过 Pub/Sub 通知在线连接，支持断线后按 ``after_sequence`` 补发；
- 事件只包含进度、当前节点、可公开错误与确认请求，不推送完整 State 或签名地址。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from app.core.config import Settings

MAX_EVENTS_PER_CHANNEL = 500
MAX_SUMMARY_STRING = 200
SENSITIVE_KEYS = frozenset(
    {"token", "access_token", "refresh_token", "password", "secret", "api_key", "authorization", "cookie", "ticket"}
)
AGENT_STATUSES = ("active", "paused", "completed", "failed", "interrupted")
AGENT_PHASES = (
    "created",
    "queued",
    "preparing",
    "analyzing",
    "waiting_craft_confirmation",
    "searching",
    "generating",
    "querying",
    "matching",
    "waiting_pricing_inputs",
    "pricing",
    "confirming",
    "copywriting",
    "reviewing",
    "publishing",
    "completed",
    "failed",
)


def iso_time(value: datetime | None = None) -> str:
    moment = value or datetime.now(UTC)
    return moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_summary(value: Any, *, depth: int = 0) -> Any:
    """工具调用摘要脱敏：移除敏感字段、截断长字符串并丢弃含签名参数的 URL 查询串。"""

    if depth > 4:
        return "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        cleaned = value.split("?", 1)[0] if "signature=" in value or "token=" in value else value
        return cleaned[:MAX_SUMMARY_STRING]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in list(value.items())[:30]:
            lowered = str(key).lower()
            if any(sensitive in lowered for sensitive in SENSITIVE_KEYS):
                continue
            result[str(key)] = sanitize_summary(item, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [sanitize_summary(item, depth=depth + 1) for item in list(value)[:20]]
    return str(value)[:MAX_SUMMARY_STRING]


class EventBus(Protocol):
    async def append(self, channel: str, event: dict[str, Any]) -> dict[str, Any]: ...

    async def read_after(self, channel: str, after_sequence: int) -> list[dict[str, Any]]: ...

    async def oldest_sequence(self, channel: str) -> int | None: ...

    def subscribe(self, channel: str) -> Any: ...


class InMemoryEventBus:
    def __init__(self, *, max_events: int = MAX_EVENTS_PER_CHANNEL) -> None:
        self._max_events = max_events
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._sequences: dict[str, int] = {}
        self._trimmed_until: dict[str, int] = {}
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._lock = asyncio.Lock()

    async def append(self, channel: str, event: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            sequence = self._sequences.get(channel, 0) + 1
            self._sequences[channel] = sequence
            stored = {**event, "sequence": sequence}
            items = self._events.setdefault(channel, [])
            items.append(stored)
            if len(items) > self._max_events:
                overflow = len(items) - self._max_events
                self._trimmed_until[channel] = items[overflow - 1]["sequence"]
                del items[:overflow]
            for queue in list(self._subscribers.get(channel, set())):
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                queue.put_nowait(stored)
            return stored

    async def read_after(self, channel: str, after_sequence: int) -> list[dict[str, Any]]:
        async with self._lock:
            return [item for item in self._events.get(channel, []) if item["sequence"] > after_sequence]

    async def oldest_sequence(self, channel: str) -> int | None:
        async with self._lock:
            items = self._events.get(channel, [])
            return items[0]["sequence"] if items else None

    @asynccontextmanager
    async def subscribe(self, channel: str) -> AsyncIterator[AsyncIterator[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.setdefault(channel, set()).add(queue)

        async def iterator() -> AsyncIterator[dict[str, Any]]:
            while True:
                yield await queue.get()

        try:
            yield iterator()
        finally:
            self._subscribers.get(channel, set()).discard(queue)
            if not self._subscribers.get(channel):
                self._subscribers.pop(channel, None)


class RedisEventBus:
    """Redis 事件列表 + Pub/Sub 总线（多进程 Worker 与 API 共享）。"""

    SEQ_PREFIX = "hl:ws:seq:"
    EVENTS_PREFIX = "hl:ws:events:"
    PUB_PREFIX = "hl:ws:pub:"

    def __init__(self, redis_url: str, *, max_events: int = MAX_EVENTS_PER_CHANNEL) -> None:
        self._redis_url = redis_url
        self._max_events = max_events
        self._client = None

    def _get_client(self):
        if self._client is None:
            from redis.asyncio import Redis

            self._client = Redis.from_url(self._redis_url, decode_responses=True)
        return self._client

    async def append(self, channel: str, event: dict[str, Any]) -> dict[str, Any]:
        client = self._get_client()
        sequence = int(await client.incr(self.SEQ_PREFIX + channel))
        stored = {**event, "sequence": sequence}
        payload = json.dumps(stored, ensure_ascii=False, separators=(",", ":"))
        pipe = client.pipeline()
        pipe.rpush(self.EVENTS_PREFIX + channel, payload)
        pipe.ltrim(self.EVENTS_PREFIX + channel, -self._max_events, -1)
        pipe.publish(self.PUB_PREFIX + channel, payload)
        await pipe.execute()
        return stored

    async def read_after(self, channel: str, after_sequence: int) -> list[dict[str, Any]]:
        client = self._get_client()
        raw_items = await client.lrange(self.EVENTS_PREFIX + channel, 0, -1)
        events = [json.loads(item) for item in raw_items]
        return [item for item in events if int(item.get("sequence", 0)) > after_sequence]

    async def oldest_sequence(self, channel: str) -> int | None:
        client = self._get_client()
        raw = await client.lindex(self.EVENTS_PREFIX + channel, 0)
        if raw is None:
            return None
        return int(json.loads(raw)["sequence"])

    @asynccontextmanager
    async def subscribe(self, channel: str) -> AsyncIterator[AsyncIterator[dict[str, Any]]]:
        client = self._get_client()
        pubsub = client.pubsub()
        await pubsub.subscribe(self.PUB_PREFIX + channel)

        async def iterator() -> AsyncIterator[dict[str, Any]]:
            while True:
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if message is None:
                    await asyncio.sleep(0.05)
                    continue
                if message.get("type") != "message":
                    continue
                data = message.get("data")
                try:
                    yield json.loads(data) if isinstance(data, str) else json.loads(data.decode("utf-8"))
                except (TypeError, ValueError):
                    continue

        try:
            yield iterator()
        finally:
            try:
                await pubsub.unsubscribe(self.PUB_PREFIX + channel)
                await pubsub.aclose()
            except Exception:  # noqa: BLE001 - 连接已断开时忽略清理异常
                pass


def build_event_bus(settings: Settings) -> EventBus:
    if settings.redis_url:
        return RedisEventBus(settings.redis_url)
    return InMemoryEventBus()


class WsEventPublisher:
    """构造并发布五类服务端事件（Schema 见接口规范 12.3~12.7）。"""

    def __init__(self, bus: EventBus, *, clock: Any | None = None) -> None:
        self._bus = bus
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def bus(self) -> EventBus:
        return self._bus

    def _base(
        self,
        event_type: str,
        *,
        session_id: int,
        task_id: int | None,
        status: str,
        phase: str,
    ) -> dict[str, Any]:
        if status not in AGENT_STATUSES:
            raise ValueError(f"非法会话状态：{status}")
        if phase not in AGENT_PHASES:
            raise ValueError(f"非法会话阶段：{phase}")
        return {
            "v": 1,
            "type": event_type,
            "event_id": str(uuid.uuid4()),
            "session_id": session_id,
            "task_id": task_id,
            "status": status,
            "phase": phase,
            "timestamp": iso_time(self._clock()),
        }

    async def _append(self, channel: str, event: dict[str, Any]) -> dict[str, Any]:
        # append 会补入 channel 内递增的 sequence
        return await self._bus.append(channel, event)

    async def _emit(
        self,
        *,
        session_id: int,
        task_id: int | None,
        event_type: str,
        fields: dict[str, Any],
        status: str,
        phase: str,
        notify_task: bool = True,
    ) -> dict[str, Any]:
        event = {**self._base(event_type, session_id=session_id, task_id=task_id, status=status, phase=phase), **fields}
        stored = await self._append(f"agent:{session_id}", event)
        if task_id is not None and notify_task:
            await self._append(f"task:{task_id}", dict(event))
        return stored

    async def progress(
        self,
        *,
        session_id: int,
        task_id: int | None,
        status: str,
        phase: str,
        current_step: str,
        progress: float,
        content_delta: str | None = None,
    ) -> dict[str, Any]:
        step = (current_step or "处理中").strip()[:100] or "处理中"
        bounded = max(0.0, min(float(progress), 1.0))
        delta = content_delta[:4000] if content_delta is not None else None
        return await self._emit(
            session_id=session_id,
            task_id=task_id,
            event_type="progress",
            fields={
                "current_step": step,
                "progress": round(bounded, 4),
                "content_delta": delta,
            },
            status=status,
            phase=phase,
        )

    async def tool_call(
        self,
        *,
        session_id: int,
        task_id: int | None,
        status: str,
        phase: str,
        tool_call_id: int,
        tool_name: str,
        tool_status: str,
        input_summary: dict[str, Any] | None = None,
        output_summary: dict[str, Any] | None = None,
        latency: float | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        if tool_status not in {"started", "success", "error", "timeout"}:
            raise ValueError(f"非法工具状态：{tool_status}")
        return await self._emit(
            session_id=session_id,
            task_id=task_id,
            event_type="tool_call",
            fields={
                "tool_call_id": tool_call_id,
                "tool_name": tool_name[:100],
                "tool_status": tool_status,
                "input_summary": sanitize_summary(input_summary),
                "output_summary": sanitize_summary(output_summary),
                "latency": max(0.0, float(latency)) if latency is not None else None,
                "error_message": error_message[:500] if error_message else None,
            },
            status=status,
            phase=phase,
        )

    async def completed(
        self,
        *,
        session_id: int,
        task_id: int | None,
        work_id: int | None = None,
        analysis_id: int | None = None,
        draft_ids: list[int] | None = None,
        publish_record_id: int | None = None,
        total_tokens: int = 0,
        total_latency: float = 0.0,
    ) -> dict[str, Any]:
        return await self._emit(
            session_id=session_id,
            task_id=task_id,
            event_type="completed",
            fields={
                "result": {
                    "work_id": work_id,
                    "analysis_id": analysis_id,
                    "draft_ids": list(dict.fromkeys(draft_ids or [])),
                    "publish_record_id": publish_record_id,
                },
                "total_tokens": max(0, int(total_tokens)),
                "total_latency": max(0.0, float(total_latency)),
            },
            status="completed",
            phase="completed",
        )

    async def error(
        self,
        *,
        session_id: int,
        task_id: int | None,
        status: str,
        phase: str,
        code: int,
        message: str,
        errors: list[dict[str, str]] | None = None,
        retryable: bool = False,
    ) -> dict[str, Any]:
        if status not in {"active", "failed", "interrupted"}:
            raise ValueError("error 事件状态只能为 active/failed/interrupted")
        return await self._emit(
            session_id=session_id,
            task_id=task_id,
            event_type="error",
            fields={
                "error": {
                    "code": int(code),
                    "message": (message or "服务内部错误")[:500],
                    "errors": list(errors or []),
                },
                "retryable": bool(retryable),
            },
            status=status,
            phase=phase,
        )

    async def confirm_required(
        self,
        *,
        session_id: int,
        task_id: int | None,
        phase: str,
        confirmation_id: int,
        confirmation_type: str,
        prompt: str,
        payload: dict[str, Any],
        allowed_actions: list[str],
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        if phase not in {"confirming", "reviewing"}:
            raise ValueError("confirm_required 事件阶段只能为 confirming/reviewing")
        return await self._emit(
            session_id=session_id,
            task_id=task_id,
            event_type="confirm_required",
            fields={
                "confirmation_id": int(confirmation_id),
                "confirmation_type": confirmation_type,
                "prompt": prompt[:1000],
                "payload": payload,
                "allowed_actions": list(dict.fromkeys(allowed_actions)),
                "expires_at": expires_at,
            },
            status="active",
            phase=phase,
        )


@dataclass(frozen=True)
class ProgressSnapshot:
    session_id: int
    task_id: int | None
    status: str
    phase: str
    current_step: str
    progress: float
    total_tokens: int = 0
    total_latency: float = 0.0


async def publish_snapshot(publisher: WsEventPublisher, snapshot: ProgressSnapshot) -> dict[str, Any]:
    """断线补发存在缺口时，先持久化当前进度快照再补发后续事件。"""

    status = snapshot.status if snapshot.status in AGENT_STATUSES else "active"
    phase = snapshot.phase if snapshot.phase in AGENT_PHASES else "analyzing"
    return await publisher.progress(
        session_id=snapshot.session_id,
        task_id=snapshot.task_id,
        status=status,
        phase=phase,
        current_step=snapshot.current_step or "处理中",
        progress=snapshot.progress,
    )
