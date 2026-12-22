"""智能体与分析任务接口路由测试：状态码、幂等键、分页参数与响应包装。"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.agent import get_agent_service
from app.api.analysis import get_analysis_service
from app.api.auth import get_current_principal
from app.core.config import Settings
from app.main import create_app


def _principal(role: str = "inheritor", user_id: int = 1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _session(session_id: int = 1) -> dict:
    return {
        "session_id": session_id,
        "session_type": "analysis",
        "work_id": 1,
        "status": "active",
        "phase": "queued",
        "resumable_phase": None,
        "current_step": "排队中",
        "progress": 0.0,
        "last_message_preview": None,
        "total_tokens": 0,
        "total_latency": 0.0,
        "created_at": "2026-12-22T10:00:00Z",
        "updated_at": "2026-12-22T10:00:00Z",
    }


class FakeAgentService:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def create_session(self, principal, payload):
        self.calls.append(("create", payload.session_type, payload.work_id))
        return _session(11)

    async def list_sessions(self, principal, **kwargs):
        self.calls.append(("list", kwargs))
        return {"items": [_session(11)], "total": 1, "page": 1, "page_size": 20, "total_pages": 1}

    async def get_session(self, principal, session_id: int):
        self.calls.append(("get", session_id))
        return _session(session_id)

    async def send_message(self, principal, session_id: int, payload):
        self.calls.append(("message", session_id, payload.message))
        return {
            "message": {
                "message_id": 1,
                "session_id": session_id,
                "sender": "user",
                "content": payload.message,
                "content_type": "text",
                "sequence": 1,
                "created_at": "2026-12-22T10:00:00Z",
            },
            "session": {**_session(session_id), "phase": "searching"},
        }

    async def list_messages(self, principal, session_id: int, **kwargs):
        self.calls.append(("messages", session_id, kwargs))
        return {"items": [], "total": 0, "page": 1, "page_size": 20, "total_pages": 0}

    async def list_tool_calls(self, principal, session_id: int, **kwargs):
        self.calls.append(("tool_calls", session_id, kwargs))
        return {"items": [], "total": 0, "page": 1, "page_size": 20, "total_pages": 0}

    async def confirm(self, principal, session_id: int, payload):
        self.calls.append(("confirm", session_id, payload.action))
        return {
            "confirmation_id": 3,
            "confirmed_by": principal.user.id,
            "confirmed_at": "2026-12-22T10:00:00Z",
            "action": payload.action,
            "needs_copywriting": payload.needs_copywriting,
            "session": {**_session(session_id), "phase": "reviewing"},
        }

    async def interrupt(self, principal, session_id: int):
        self.calls.append(("interrupt", session_id))
        return {**_session(session_id), "status": "interrupted"}

    async def resume(self, principal, session_id: int):
        self.calls.append(("resume", session_id))
        return {**_session(session_id), "status": "active"}


class FakeAnalysisService:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def create_analysis_task(self, principal, work_id, payload, *, idempotency_key: str):
        self.calls.append(("create", work_id, idempotency_key, payload.expected_status))
        return {
            "task_id": 5,
            "work_id": work_id,
            "session_id": 1,
            "status": "queued",
            "phase": "queued",
            "progress": 0.0,
            "current_step": "排队中",
            "result_work_id": None,
            "error": None,
            "created_at": "2026-12-22T10:00:00Z",
            "started_at": None,
            "finished_at": None,
        }

    async def get_analysis_task(self, principal, task_id: int):
        self.calls.append(("task", task_id))
        return {
            "task_id": task_id,
            "work_id": 1,
            "session_id": 1,
            "status": "succeeded",
            "phase": "completed",
            "progress": 1.0,
            "current_step": "已完成",
            "result_work_id": 1,
            "error": None,
            "created_at": "2026-12-22T10:00:00Z",
            "started_at": "2026-12-22T10:00:01Z",
            "finished_at": "2026-12-22T10:00:05Z",
        }

    async def get_work_analysis(self, principal, work_id: int):
        self.calls.append(("analysis", work_id))
        return {
            "work_id": work_id,
            "task_id": 5,
            "craft_type_pred": "ceramic",
            "craft_confidence": 0.9,
            "sub_type_pred": "blue_and_white",
            "sub_confidence": 0.8,
            "style_tags": [],
            "complexity_score": 60.0,
            "quality_score": None,
            "grad_cam_urls": [],
            "vl_review": None,
            "suggestions": [],
            "model_version": {"image": "v1", "vl": "v1", "text": "v1"},
            "inference_time": 0.5,
            "created_at": "2026-12-22T10:00:05Z",
        }


def _client():
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key="test-secret")
    app = create_app(settings)
    agent_service = FakeAgentService()
    analysis_service = FakeAnalysisService()
    app.state.agent_service = agent_service
    app.state.analysis_service = analysis_service
    app.dependency_overrides[get_agent_service] = lambda: agent_service
    app.dependency_overrides[get_analysis_service] = lambda: analysis_service
    app.dependency_overrides[get_current_principal] = lambda: _principal()
    return TestClient(app), agent_service, analysis_service


def test_agent_route_idempotency_and_session_endpoints() -> None:
    client, service, _ = _client()
    payload = {"session_type": "analysis", "work_id": 1}

    missing = client.post("/api/v1/agent/sessions", json=payload)
    assert missing.status_code == 400 and missing.json()["code"] == 40001

    headers = {"Idempotency-Key": "agent-create-1"}
    created = client.post("/api/v1/agent/sessions", json=payload, headers=headers)
    assert created.status_code == 202, created.text
    assert created.json()["data"]["session_id"] == 11
    replay = client.post("/api/v1/agent/sessions", json=payload, headers=headers)
    assert replay.status_code == 202 and replay.json()["data"]["session_id"] == 11
    conflict = client.post("/api/v1/agent/sessions", json={"session_type": "chat", "message": "你好"}, headers=headers)
    assert conflict.status_code == 409 and conflict.json()["code"] == 40901

    listed = client.get("/api/v1/agent/sessions", params={"session_type": "analysis", "status": "active"})
    assert listed.status_code == 200 and listed.json()["data"]["total"] == 1
    detail = client.get("/api/v1/agent/sessions/11")
    assert detail.status_code == 200 and detail.json()["data"]["session_id"] == 11

    msg_headers = {"Idempotency-Key": "agent-msg-1"}
    message = client.post(
        "/api/v1/agent/sessions/11/messages",
        json={"message": "请继续", "expected_phase": "searching"},
        headers=msg_headers,
    )
    assert message.status_code == 202, message.text
    assert message.json()["data"]["message"]["content"] == "请继续"
    assert message.json()["data"]["session"]["phase"] == "searching"

    history = client.get("/api/v1/agent/sessions/11/messages", params={"after_sequence": 0, "page_size": 200})
    assert history.status_code == 200
    too_large = client.get("/api/v1/agent/sessions/11/messages", params={"page_size": 201})
    assert too_large.status_code == 400 and too_large.json()["code"] == 40001
    tools = client.get("/api/v1/agent/sessions/11/tool-calls", params={"tool_name": "search_knowledge"})
    assert tools.status_code == 200

    confirm = client.post(
        "/api/v1/agent/sessions/11/confirm",
        json={"action": "approve", "expected_phase": "reviewing"},
    )
    assert confirm.status_code == 202, confirm.text
    assert confirm.json()["data"]["action"] == "approve"
    invalid_confirm = client.post(
        "/api/v1/agent/sessions/11/confirm",
        json={"action": "modify", "expected_phase": "reviewing"},
    )
    assert invalid_confirm.status_code == 400 and invalid_confirm.json()["code"] == 40001

    interrupted = client.post("/api/v1/agent/sessions/11/interrupt")
    assert interrupted.status_code == 200 and interrupted.json()["data"]["status"] == "interrupted"
    resume_no_key = client.post("/api/v1/agent/sessions/11/resume")
    assert resume_no_key.status_code == 400
    resume = client.post("/api/v1/agent/sessions/11/resume", headers={"Idempotency-Key": "resume-1"})
    assert resume.status_code == 202 and resume.json()["data"]["status"] == "active"

    assert ("create", "analysis", 1) in service.calls
    assert ("confirm", 11, "approve") in service.calls
    assert ("interrupt", 11) in service.calls


def test_analysis_routes_idempotency_and_queries() -> None:
    client, _, service = _client()
    payload = {"knowledge_top_k": 3, "expected_status": "draft"}
    missing = client.post("/api/v1/works/1/analysis", json=payload)
    assert missing.status_code == 400 and missing.json()["code"] == 40001

    headers = {"Idempotency-Key": "analysis-api-1"}
    created = client.post("/api/v1/works/1/analysis", json=payload, headers=headers)
    assert created.status_code == 202, created.text
    assert created.json()["data"]["task_id"] == 5 and created.json()["data"]["status"] == "queued"
    replay = client.post("/api/v1/works/1/analysis", json=payload, headers=headers)
    assert replay.status_code == 202 and replay.json()["data"]["task_id"] == 5

    task = client.get("/api/v1/analysis-tasks/5")
    assert task.status_code == 200 and task.json()["data"]["status"] == "succeeded"
    analysis = client.get("/api/v1/works/1/analysis")
    assert analysis.status_code == 200 and analysis.json()["data"]["craft_type_pred"] == "ceramic"
    assert ("create", 1, "analysis-api-1", "draft") in service.calls
