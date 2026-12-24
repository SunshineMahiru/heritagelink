"""WebSocket 一次性票据接口自动化用例（P4-03，接口规范第 12 节）。

验证通道票据的正常签发、参数异常（通道类型/资源 ID）、权限异常（非所有者、缺少登录态）、
状态冲突（已完成会话）与资源不存在；票据本身的一次性消费与过期由既有单元测试覆盖。
"""

from __future__ import annotations

from api_support import auth_header
from flow_support import FlowEnv

from app.api.ws import WsHub, get_ws_hub
from app.services.ws_tickets import (
    InMemoryTicketStore,
    SessionBrief,
    TaskBrief,
    WsTicketService,
)

TICKETS_URL = "/api/v1/ws/tickets"
NOW_TS = 1_800_000_000.0


class StubWsLookup:
    async def get_session(self, session_id: int):
        return self.sessions.get(session_id)

    async def get_task(self, task_id: int):
        return self.tasks.get(task_id)

    def __init__(self, owner_user_id: int) -> None:
        self.sessions = {
            1: SessionBrief(
                id=1,
                user_id=owner_user_id,
                work_id=201,
                status="active",
                phase="searching",
                current_step="检索知识库",
                progress=0.6,
                total_tokens=120,
                total_latency=2.5,
            ),
            2: SessionBrief(
                id=2,
                user_id=owner_user_id,
                work_id=201,
                status="completed",
                phase="completed",
                current_step=None,
                progress=1.0,
            ),
            3: SessionBrief(
                id=3,
                user_id=owner_user_id + 99,
                work_id=203,
                status="active",
                phase="analyzing",
                current_step=None,
                progress=0.1,
            ),
        }
        self.tasks = {
            10: TaskBrief(
                id=10,
                requester_id=owner_user_id,
                status="running",
                session_id=1,
                work_id=201,
                phase="analyzing",
                progress=0.4,
            ),
            12: TaskBrief(
                id=12,
                requester_id=owner_user_id + 99,
                status="running",
                session_id=3,
                work_id=203,
                phase="analyzing",
            ),
        }


def _ws_env() -> tuple[FlowEnv, StubWsLookup, InMemoryTicketStore]:
    env = FlowEnv()
    lookup = StubWsLookup(env.inheritor_uid)
    store = InMemoryTicketStore(clock=lambda: NOW_TS)
    service = WsTicketService(
        store, lookup, app_base_url="https://api.example.com", clock=lambda: NOW_TS
    )
    hub = WsHub(
        ticket_service=service, publisher=env.app.state.ws_publisher, lookup=lookup
    )
    env.app.dependency_overrides[get_ws_hub] = lambda: hub
    return env, lookup, store


def test_ws_ticket_requires_authentication() -> None:
    env, _, _ = _ws_env()
    try:
        response = env.client.post(
            TICKETS_URL, json={"channel_type": "agent_session", "resource_id": 1}
        )
        assert response.status_code == 401 and response.json()["code"] == 40101
    finally:
        env.close()


def test_ws_ticket_create_for_owned_session_and_task() -> None:
    env, _, store = _ws_env()
    try:
        headers = env.headers(env.inheritor_token)
        session_ticket = env.client.post(
            TICKETS_URL,
            json={"channel_type": "agent_session", "resource_id": 1},
            headers=headers,
        )
        assert session_ticket.status_code == 200, session_ticket.text
        data = session_ticket.json()["data"]
        assert data["expires_in"] == 60
        assert data["websocket_url"] == "wss://api.example.com/api/v1/ws/agent/1"
        assert len(data["ticket"]) >= 32
        assert len(store._tickets) == 1

        task_ticket = env.client.post(
            TICKETS_URL,
            json={"channel_type": "analysis_task", "resource_id": 10},
            headers=headers,
        )
        assert task_ticket.status_code == 200, task_ticket.text
        assert (
            task_ticket.json()["data"]["websocket_url"]
            == "wss://api.example.com/api/v1/ws/tasks/10"
        )
        assert len(store._tickets) == 2
    finally:
        env.close()


def test_ws_ticket_validation_errors() -> None:
    env, _, _ = _ws_env()
    try:
        headers = env.headers(env.inheritor_token)
        invalid_payloads = [
            {},
            {"channel_type": "unknown", "resource_id": 1},
            {"channel_type": "agent_session", "resource_id": 0},
            {"channel_type": "agent_session", "resource_id": "1x"},
            {"channel_type": "agent_session", "resource_id": 1, "extra": True},
        ]
        for payload in invalid_payloads:
            response = env.client.post(TICKETS_URL, json=payload, headers=headers)
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001
    finally:
        env.close()


def test_ws_ticket_permission_and_state_errors() -> None:
    env, _, _ = _ws_env()
    try:
        headers = env.headers(env.inheritor_token)
        foreign_session = env.client.post(
            TICKETS_URL,
            json={"channel_type": "agent_session", "resource_id": 3},
            headers=headers,
        )
        assert (
            foreign_session.status_code == 403
            and foreign_session.json()["code"] == 40303
        )

        completed = env.client.post(
            TICKETS_URL,
            json={"channel_type": "agent_session", "resource_id": 2},
            headers=headers,
        )
        assert completed.status_code == 409 and completed.json()["code"] == 40903

        missing = env.client.post(
            TICKETS_URL,
            json={"channel_type": "agent_session", "resource_id": 999},
            headers=headers,
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401

        foreign_task = env.client.post(
            TICKETS_URL,
            json={"channel_type": "analysis_task", "resource_id": 12},
            headers=headers,
        )
        assert foreign_task.status_code == 403 and foreign_task.json()["code"] == 40303

        buyer = env.client.post(
            TICKETS_URL,
            json={"channel_type": "agent_session", "resource_id": 1},
            headers=auth_header(env.buyer_token),
        )
        assert buyer.status_code == 403 and buyer.json()["code"] == 40303
    finally:
        env.close()
