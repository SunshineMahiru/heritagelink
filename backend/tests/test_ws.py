"""WebSocket 票据、事件 Schema 与断线补发测试（P3-11）。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.auth import get_current_principal
from app.api.ws import WsHub, get_ws_hub
from app.core.config import Settings
from app.core.errors import ApiError
from app.main import create_app
from app.services.ws_events import (
    AGENT_PHASES,
    AGENT_STATUSES,
    InMemoryEventBus,
    WsEventPublisher,
    sanitize_summary,
)
from app.services.ws_tickets import (
    InMemoryTicketStore,
    SessionBrief,
    TaskBrief,
    TicketRecord,
    WsTicketService,
)

NOW_TS = 1_700_000_000.0


def _principal(role: str = "inheritor", user_id: int = 1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


class FakeLookup:
    def __init__(self) -> None:
        self.sessions: dict[int, SessionBrief] = {
            1: SessionBrief(
                id=1,
                user_id=1,
                work_id=1,
                status="active",
                phase="searching",
                current_step="检索知识库",
                progress=0.6,
                total_tokens=120,
                total_latency=2.5,
            ),
            2: SessionBrief(
                id=2,
                user_id=1,
                work_id=1,
                status="completed",
                phase="completed",
                current_step=None,
                progress=1.0,
            ),
            3: SessionBrief(
                id=3,
                user_id=9,
                work_id=2,
                status="active",
                phase="analyzing",
                current_step="分析图片",
                progress=0.2,
            ),
        }
        self.tasks: dict[int, TaskBrief] = {
            10: TaskBrief(
                id=10, requester_id=1, status="running", session_id=1, work_id=1, phase="analyzing", progress=0.4
            ),
            11: TaskBrief(
                id=11, requester_id=1, status="succeeded", session_id=1, work_id=1, phase="completed", progress=1.0
            ),
            12: TaskBrief(
                id=12, requester_id=5, status="running", session_id=3, work_id=2, phase="analyzing", progress=0.1
            ),
        }

    async def get_session(self, session_id: int):
        return self.sessions.get(session_id)

    async def get_task(self, task_id: int):
        return self.tasks.get(task_id)


def _ticket_service(lookup=None, *, clock=None):
    store = InMemoryTicketStore(clock=clock or (lambda: NOW_TS))
    return WsTicketService(
        store, lookup or FakeLookup(), app_base_url="https://api.example.com", clock=clock or (lambda: NOW_TS)
    )


def test_ticket_is_single_use_owner_bound_and_expires() -> None:
    now = [NOW_TS]
    lookup = FakeLookup()
    service = _ticket_service(lookup, clock=lambda: now[0])

    data = asyncio.run(service.create_ticket(_principal(), channel_type="agent_session", resource_id=1))
    ticket = data["ticket"]
    assert len(ticket) >= 32
    assert data["expires_in"] == 60
    assert data["websocket_url"] == "wss://api.example.com/api/v1/ws/agent/1"

    record = asyncio.run(service.consume_ticket(ticket))
    assert record is not None and record.user_id == 1 and record.channel_type == "agent_session"
    assert asyncio.run(service.consume_ticket(ticket)) is None

    second = asyncio.run(service.create_ticket(_principal(), channel_type="agent_session", resource_id=1))["ticket"]
    now[0] += 61
    assert asyncio.run(service.consume_ticket(second)) is None

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_ticket(_principal(), channel_type="agent_session", resource_id=3))
    assert exc_info.value.code == 40303

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_ticket(_principal(), channel_type="agent_session", resource_id=2))
    assert exc_info.value.code == 40903

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_ticket(_principal(), channel_type="agent_session", resource_id=99))
    assert exc_info.value.code == 40401

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_ticket(_principal(), channel_type="other", resource_id=1))
    assert exc_info.value.code == 40001

    task_data = asyncio.run(service.create_ticket(_principal(), channel_type="analysis_task", resource_id=10))
    assert task_data["websocket_url"] == "wss://api.example.com/api/v1/ws/tasks/10"
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_ticket(_principal(), channel_type="analysis_task", resource_id=11))
    assert exc_info.value.code == 40903
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_ticket(_principal(), channel_type="analysis_task", resource_id=12))
    assert exc_info.value.code == 40303


def test_publisher_emits_five_event_types_with_sequences_and_sanitized_summaries() -> None:
    bus = InMemoryEventBus()
    publisher = WsEventPublisher(bus)

    async def scenario():
        first = await publisher.progress(
            session_id=1, task_id=10, status="active", phase="analyzing", current_step="分析图片", progress=0.35
        )
        second = await publisher.tool_call(
            session_id=1,
            task_id=10,
            status="active",
            phase="analyzing",
            tool_call_id=5,
            tool_name="analyze_work_image",
            tool_status="success",
            input_summary={"work_id": 1, "api_key": "secret", "url": "https://x/y?signature=abc"},
            output_summary={"craft_type": "ceramic", "confidence": 0.91},
            latency=1.2,
        )
        third = await publisher.confirm_required(
            session_id=1,
            task_id=None,
            phase="confirming",
            confirmation_id=7,
            confirmation_type="pricing",
            prompt="请确认定价",
            payload={"pricing_id": 3},
            allowed_actions=["approve", "modify", "reject"],
        )
        fourth = await publisher.error(
            session_id=1,
            task_id=None,
            status="failed",
            phase="failed",
            code=50003,
            message="大模型调用失败",
            retryable=False,
        )
        fifth = await publisher.completed(
            session_id=1, task_id=10, work_id=1, analysis_id=2, draft_ids=[3, 3, 4], total_tokens=50, total_latency=1.0
        )
        return first, second, third, fourth, fifth

    events = asyncio.run(scenario())
    assert [event["sequence"] for event in events] == [1, 2, 3, 4, 5]
    assert [event["type"] for event in events] == [
        "progress",
        "tool_call",
        "confirm_required",
        "error",
        "completed",
    ]
    for event in events:
        assert event["v"] == 1
        assert event["status"] in AGENT_STATUSES
        assert event["phase"] in AGENT_PHASES
        assert event["event_id"] and event["timestamp"].endswith("Z")
    tool_event = events[1]
    assert tool_event["input_summary"] == {"work_id": 1, "url": "https://x/y"}
    assert tool_event["latency"] == 1.2
    assert events[2]["allowed_actions"] == ["approve", "modify", "reject"]
    assert events[4]["result"] == {"work_id": 1, "analysis_id": 2, "draft_ids": [3, 4], "publish_record_id": None}
    # 任务频道有独立递增序号
    task_events = asyncio.run(bus.read_after("task:10", 0))
    assert [item["sequence"] for item in task_events][:2] == [1, 2]
    assert task_events[0]["session_id"] == 1 and task_events[0]["task_id"] == 10

    assert sanitize_summary({"password": "x", "nested": {"token": "t", "ok": 1}}) == {"nested": {"ok": 1}}


def test_gap_replay_returns_snapshot_when_events_trimmed() -> None:
    bus = InMemoryEventBus(max_events=5)
    publisher = WsEventPublisher(bus)

    async def fill():
        for index in range(8):
            await publisher.progress(
                session_id=1,
                task_id=None,
                status="active",
                phase="analyzing",
                current_step=f"步骤{index}",
                progress=index / 10,
            )

    asyncio.run(fill())
    stored = asyncio.run(bus.read_after("agent:1", 0))
    assert [item["sequence"] for item in stored] == [4, 5, 6, 7, 8]
    assert asyncio.run(bus.oldest_sequence("agent:1")) == 4


def test_ws_ticket_http_endpoint_and_replay() -> None:
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key="test-secret")
    app = create_app(settings)
    lookup = FakeLookup()
    bus = InMemoryEventBus()
    publisher = WsEventPublisher(bus)
    ticket_service = _ticket_service(lookup)
    hub = WsHub(ticket_service=ticket_service, publisher=publisher, lookup=lookup)
    app.dependency_overrides[get_ws_hub] = lambda: hub
    app.dependency_overrides[get_current_principal] = lambda: _principal()
    client = TestClient(app)

    ticket_response = client.post("/api/v1/ws/tickets", json={"channel_type": "agent_session", "resource_id": 1})
    assert ticket_response.status_code == 200, ticket_response.text
    payload = ticket_response.json()["data"]
    assert payload["expires_in"] == 60 and payload["ticket"]

    asyncio.run(
        publisher.progress(
            session_id=1, task_id=None, status="active", phase="analyzing", current_step="步骤一", progress=0.2
        )
    )
    asyncio.run(
        publisher.progress(
            session_id=1, task_id=None, status="active", phase="searching", current_step="步骤二", progress=0.5
        )
    )

    ticket = client.post("/api/v1/ws/tickets", json={"channel_type": "agent_session", "resource_id": 1}).json()["data"][
        "ticket"
    ]
    with client.websocket_connect(f"/api/v1/ws/agent/1?ticket={ticket}&after_sequence=0") as websocket:
        first = websocket.receive_json()
        second = websocket.receive_json()
    assert first["sequence"] == 1 and first["type"] == "progress" and first["current_step"] == "步骤一"
    assert second["sequence"] == 2 and second["phase"] == "searching"

    ticket = client.post("/api/v1/ws/tickets", json={"channel_type": "agent_session", "resource_id": 1}).json()["data"][
        "ticket"
    ]
    with client.websocket_connect(f"/api/v1/ws/agent/1?ticket={ticket}&after_sequence=1") as websocket:
        resumed = websocket.receive_json()
    assert resumed["sequence"] == 2 and resumed["current_step"] == "步骤二"

    # 票据一次性消费：重复使用同一票据被拒绝 4401
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/api/v1/ws/agent/1?ticket={ticket}") as websocket:
            websocket.receive_json()
    assert exc_info.value.code == 4401

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/ws/agent/1?ticket=invalid") as websocket:
            websocket.receive_json()
    assert exc_info.value.code == 4401

    # 票据绑定资源，换频道按 4403 关闭
    ticket = client.post("/api/v1/ws/tickets", json={"channel_type": "agent_session", "resource_id": 1}).json()["data"][
        "ticket"
    ]
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/api/v1/ws/tasks/10?ticket={ticket}") as websocket:
            websocket.receive_json()
    assert exc_info.value.code == 4403


def test_ws_gap_sends_progress_snapshot_first() -> None:
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key="test-secret")
    app = create_app(settings)
    lookup = FakeLookup()
    bus = InMemoryEventBus(max_events=3)
    publisher = WsEventPublisher(bus)
    hub = WsHub(ticket_service=_ticket_service(lookup), publisher=publisher, lookup=lookup)
    app.dependency_overrides[get_ws_hub] = lambda: hub
    app.dependency_overrides[get_current_principal] = lambda: _principal()
    client = TestClient(app)

    async def fill():
        for index in range(6):
            await publisher.progress(
                session_id=1,
                task_id=None,
                status="active",
                phase="analyzing",
                current_step=f"步骤{index}",
                progress=index / 10,
            )

    asyncio.run(fill())
    ticket = client.post("/api/v1/ws/tickets", json={"channel_type": "agent_session", "resource_id": 1}).json()["data"][
        "ticket"
    ]
    with client.websocket_connect(f"/api/v1/ws/agent/1?ticket={ticket}&after_sequence=1") as websocket:
        snapshot = websocket.receive_json()
    # 无法补发被裁剪事件时，先推送当前会话进度快照（序号继续递增）
    assert snapshot["type"] == "progress"
    assert snapshot["sequence"] == 7
    assert snapshot["current_step"] == "检索知识库"
    assert snapshot["progress"] == 0.6 and snapshot["phase"] == "searching"
    assert snapshot["status"] == "active"


def test_ticket_store_record_json_roundtrip() -> None:
    record = TicketRecord(ticket="t", user_id=1, channel_type="agent_session", resource_id=2, expires_at=100.0)
    data = json.loads(record.to_json())
    assert data == {"user_id": 1, "channel_type": "agent_session", "resource_id": 2, "expires_at": 100.0}


def test_ws_dependency_accepts_websocket_connection_without_override() -> None:
    """回归：未覆盖依赖时 WebSocket 路由的 get_ws_hub 必须能注入连接上下文（真实 Docker 暴露 500 缺陷）。"""

    from app.api.ws import get_ws_hub

    lookup = FakeLookup()
    bus = InMemoryEventBus()
    mini = FastAPI()
    mini.state.database = SimpleNamespace(configured=True)
    mini.state.ws_lookup = lookup
    mini.state.ws_ticket_store = InMemoryTicketStore(clock=lambda: NOW_TS)
    mini.state.ws_publisher = WsEventPublisher(bus)
    mini.state.settings = SimpleNamespace(app_base_url="http://testserver")

    @mini.websocket("/ws-check")
    async def ws_check(websocket: WebSocket, hub: WsHub = Depends(get_ws_hub)) -> None:
        await websocket.accept()
        await websocket.send_json({"lookup": hub.lookup is lookup, "has_publisher": hub.publisher is not None})
        await websocket.close()

    client = TestClient(mini)
    with client.websocket_connect("/ws-check") as websocket:
        assert websocket.receive_json() == {"lookup": True, "has_publisher": True}
