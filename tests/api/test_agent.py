"""智能体会话与作品分析任务接口自动化用例（P4-03，接口规范 3.10~3.12 / 4.2~4.10）。

覆盖会话创建/列表/消息/工具记录/人工确认/中断恢复与分析任务受理/查询接口的正常、
参数异常与权限异常场景；使用路由层真实鉴权与幂等中间件，服务层使用记录替身隔离数据库。
"""

from __future__ import annotations

from api_support import auth_header
from fastapi.testclient import TestClient
from flow_support import FlowEnv

SESSIONS_URL = "/api/v1/agent/sessions"
SESSION_URL = "/api/v1/agent/sessions/{session_id}"
SESSION_TITLE_URL = "/api/v1/agent/sessions/{session_id}"
MESSAGES_URL = "/api/v1/agent/sessions/{session_id}/messages"
TOOL_CALLS_URL = "/api/v1/agent/sessions/{session_id}/tool-calls"
CONFIRM_URL = "/api/v1/agent/sessions/{session_id}/confirm"
INTERRUPT_URL = "/api/v1/agent/sessions/{session_id}/interrupt"
RESUME_URL = "/api/v1/agent/sessions/{session_id}/resume"
WORK_ANALYSIS_URL = "/api/v1/works/{work_id}/analysis"
ANALYSIS_TASK_URL = "/api/v1/analysis-tasks/{task_id}"


# ---------------------------------------------------------------------------
# 认证与权限
# ---------------------------------------------------------------------------
def test_agent_and_analysis_routes_require_authentication() -> None:
    env = FlowEnv()
    try:
        requests = (
            ("POST", SESSIONS_URL, {"session_type": "analysis", "work_id": 201}),
            ("GET", SESSIONS_URL, None),
            ("GET", SESSION_URL.format(session_id=11), None),
            ("PATCH", SESSION_TITLE_URL.format(session_id=11), {"title": "改个标题"}),
            ("POST", MESSAGES_URL.format(session_id=11), {"message": "请继续"}),
            ("GET", MESSAGES_URL.format(session_id=11), None),
            ("GET", TOOL_CALLS_URL.format(session_id=11), None),
            (
                "POST",
                CONFIRM_URL.format(session_id=11),
                {"action": "approve", "expected_phase": "reviewing"},
            ),
            ("POST", INTERRUPT_URL.format(session_id=11), None),
            ("POST", RESUME_URL.format(session_id=11), None),
            ("POST", WORK_ANALYSIS_URL.format(work_id=201), {}),
            ("GET", ANALYSIS_TASK_URL.format(task_id=5), None),
            ("GET", WORK_ANALYSIS_URL.format(work_id=201), None),
        )
        for method, url, body in requests:
            response = env.client.request(method, url, json=body)
            assert response.status_code == 401, url
            assert response.json()["code"] == 40101
    finally:
        env.close()


def test_buyer_cannot_create_session_or_analysis_task() -> None:
    env = FlowEnv()
    try:
        buyer_headers = env.headers(env.buyer_token)
        session = env.client.post(
            SESSIONS_URL,
            json={"session_type": "analysis", "work_id": 201},
            headers={**buyer_headers, "Idempotency-Key": "buyer-session-1"},
        )
        assert session.status_code == 403 and session.json()["code"] == 40301

        message = env.client.post(
            MESSAGES_URL.format(session_id=11),
            json={"message": "买家尝试发送消息"},
            headers={**buyer_headers, "Idempotency-Key": "buyer-message-1"},
        )
        assert message.status_code == 403 and message.json()["code"] == 40301

        confirm = env.client.post(
            CONFIRM_URL.format(session_id=11),
            json={"action": "approve", "expected_phase": "reviewing"},
            headers=buyer_headers,
        )
        assert confirm.status_code == 403 and confirm.json()["code"] == 40301

        analysis = env.client.post(
            WORK_ANALYSIS_URL.format(work_id=201),
            json={"expected_status": "draft"},
            headers={**buyer_headers, "Idempotency-Key": "buyer-analysis-1"},
        )
        assert analysis.status_code == 403 and analysis.json()["code"] == 40301
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 智能体会话
# ---------------------------------------------------------------------------
def test_create_session_requires_idempotency_and_replays() -> None:
    env = FlowEnv()
    try:
        payload = {"session_type": "analysis", "work_id": 201}
        missing = env.client.post(
            SESSIONS_URL, json=payload, headers=auth_header(env.inheritor_token)
        )
        assert missing.status_code == 400 and missing.json()["code"] == 40001

        headers = env.headers(env.inheritor_token, key="agent-create-1")
        created = env.client.post(SESSIONS_URL, json=payload, headers=headers)
        assert created.status_code == 202, created.text
        data = created.json()["data"]
        assert (
            data["session_id"] == 11
            and data["status"] == "active"
            and data["phase"] == "queued"
        )

        replay = env.client.post(SESSIONS_URL, json=payload, headers=headers)
        assert replay.status_code == 202 and replay.json()["data"]["session_id"] == 11
        assert (
            len([call for call in env.agent_service.calls if call[0] == "create"]) == 1
        )

        conflict = env.client.post(
            SESSIONS_URL,
            json={"session_type": "chat", "message": "你好"},
            headers=headers,
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == 40901

        chat = env.client.post(
            SESSIONS_URL,
            json={"session_type": "chat", "message": "如何保养青花瓷？"},
            headers=env.headers(env.inheritor_token, key="agent-chat-1"),
        )
        assert chat.status_code == 202, chat.text
        assert env.agent_service.calls[-1] == (
            "create",
            env.inheritor_uid,
            "chat",
            None,
            "如何保养青花瓷？",
        )
    finally:
        env.close()


def test_create_session_validation_errors() -> None:
    env = FlowEnv()
    try:
        invalid_payloads = [
            {},
            {"session_type": "analysis"},
            {"session_type": "market_match"},
            {"session_type": "copywriting", "work_id": 0},
            {"session_type": "chat"},
            {"session_type": "chat", "message": "   "},
            {"session_type": "chat", "message": "x" * 4001},
            {"session_type": "unknown", "work_id": 201},
            {"session_type": "analysis", "work_id": 201, "extra": True},
        ]
        for index, payload in enumerate(invalid_payloads, start=1):
            response = env.client.post(
                SESSIONS_URL,
                json=payload,
                headers=env.headers(
                    env.inheritor_token, key=f"session-invalid-{index}"
                ),
            )
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001

        analysis = env.client.post(
            SESSIONS_URL,
            json={"session_type": "analysis", "work_id": 201},
            headers=env.headers(env.inheritor_token, key="session-valid-1"),
        )
        assert analysis.status_code == 202
    finally:
        env.close()


def test_session_list_detail_and_query_validation() -> None:
    env = FlowEnv()
    try:
        headers = env.headers(env.inheritor_token)
        listed = env.client.get(
            SESSIONS_URL,
            params={
                "session_type": "analysis",
                "status": "active",
                "page": 1,
                "page_size": 20,
            },
            headers=headers,
        )
        assert listed.status_code == 200
        data = listed.json()["data"]
        assert data["total"] == 1 and data["items"][0]["session_id"] == 11
        assert data["page"] == 1 and data["total_pages"] == 1

        for params in ({"page": 0}, {"page_size": 101}, {"work_id": 0}, {"user_id": 0}):
            bad = env.client.get(SESSIONS_URL, params=params, headers=headers)
            assert bad.status_code == 400, params
            assert bad.json()["code"] == 40001

        detail = env.client.get(SESSION_URL.format(session_id=11), headers=headers)
        assert detail.status_code == 200 and detail.json()["data"]["session_id"] == 11
    finally:
        env.close()


def test_patch_session_title_permissions_and_validation() -> None:
    """B-QA-04：会话标题重命名接口纳入接口遍历、未认证/跨用户越权与参数校验回归守护。"""

    env = FlowEnv()
    try:
        url = SESSION_TITLE_URL.format(session_id=11)
        owner = env.client.patch(url, json={"title": "  青花 分水 方案  "}, headers=auth_header(env.inheritor_token))
        assert owner.status_code == 200, owner.text
        body = owner.json()["data"]
        assert body["session_id"] == 11 and body["title"] == "青花 分水 方案"
        assert ("update_title", env.inheritor_uid, 11, "青花 分水 方案") in env.agent_service.calls

        # 跨用户越权修改他人会话：拒绝且不改标题
        before = list(env.agent_service.calls)
        other = env.client.patch(url, json={"title": "越权改标题"}, headers=auth_header(env.other_inheritor_token))
        assert other.status_code == 403 and other.json()["code"] == 40303
        buyer = env.client.patch(url, json={"title": "买家改标题"}, headers=auth_header(env.buyer_token))
        assert buyer.status_code == 403 and buyer.json()["code"] == 40303
        assert env.agent_service.calls == before + [("update_title", env.other_inheritor_uid, 11, "越权改标题")] + [
            ("update_title", env.buyer_uid, 11, "买家改标题")
        ]

        # 参数校验：空标题、超长、多余字段均 40001；不存在会话语义为 40401
        for bad_payload in ({"title": ""}, {"title": "   "}, {"title": "长" * 61}, {"title": "合法", "extra": 1}):
            bad = env.client.patch(url, json=bad_payload, headers=auth_header(env.inheritor_token))
            assert bad.status_code == 400, bad_payload
            assert bad.json()["code"] == 40001
        missing = env.client.patch(
            SESSION_TITLE_URL.format(session_id=999), json={"title": "不存在的会话"}, headers=auth_header(env.inheritor_token)
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401
    finally:
        env.close()


def test_send_message_idempotency_and_validation() -> None:
    env = FlowEnv()
    try:
        missing_key = env.client.post(
            MESSAGES_URL.format(session_id=11),
            json={"message": "请继续"},
            headers=auth_header(env.inheritor_token),
        )
        assert missing_key.status_code == 400 and missing_key.json()["code"] == 40001

        headers = env.headers(env.inheritor_token, key="agent-msg-1")
        payload = {"message": "请继续", "expected_phase": "searching"}
        sent = env.client.post(
            MESSAGES_URL.format(session_id=11), json=payload, headers=headers
        )
        assert sent.status_code == 202, sent.text
        data = sent.json()["data"]
        assert (
            data["message"]["content"] == "请继续"
            and data["message"]["sender"] == "user"
        )
        assert data["session"]["phase"] == "searching"

        replay = env.client.post(
            MESSAGES_URL.format(session_id=11), json=payload, headers=headers
        )
        assert (
            replay.status_code == 202
            and replay.json()["data"]["message"]["content"] == "请继续"
        )
        assert (
            len([call for call in env.agent_service.calls if call[0] == "message"]) == 1
        )

        conflict = env.client.post(
            MESSAGES_URL.format(session_id=11),
            json={"message": "不同内容"},
            headers=headers,
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == 40901

        for index, bad_payload in enumerate(
            (
                {"message": ""},
                {"message": "   "},
                {"message": "x" * 4001},
                {"unknown": 1},
            ),
            start=1,
        ):
            bad = env.client.post(
                MESSAGES_URL.format(session_id=11),
                json=bad_payload,
                headers=env.headers(env.inheritor_token, key=f"agent-msg-bad-{index}"),
            )
            assert bad.status_code == 400, bad_payload
            assert bad.json()["code"] == 40001

    finally:
        env.close()


def test_message_history_and_tool_calls_query_validation() -> None:
    env = FlowEnv()
    try:
        headers = env.headers(env.inheritor_token)
        history = env.client.get(
            MESSAGES_URL.format(session_id=11),
            params={"after_sequence": 0, "page_size": 200},
            headers=headers,
        )
        assert history.status_code == 200 and history.json()["data"]["total"] == 0

        for params in ({"after_sequence": -1}, {"page": 0}, {"page_size": 201}):
            bad = env.client.get(
                MESSAGES_URL.format(session_id=11), params=params, headers=headers
            )
            assert bad.status_code == 400, params
            assert bad.json()["code"] == 40001

        tools = env.client.get(
            TOOL_CALLS_URL.format(session_id=11),
            params={"tool_name": "search_knowledge"},
            headers=headers,
        )
        assert tools.status_code == 200 and tools.json()["data"]["total"] == 0

        too_long_tool = env.client.get(
            TOOL_CALLS_URL.format(session_id=11),
            params={"tool_name": "x" * 101},
            headers=headers,
        )
        assert (
            too_long_tool.status_code == 400 and too_long_tool.json()["code"] == 40001
        )

        bad_page = env.client.get(
            TOOL_CALLS_URL.format(session_id=11),
            params={"page_size": 101},
            headers=headers,
        )
        assert bad_page.status_code == 400 and bad_page.json()["code"] == 40001
    finally:
        env.close()


def test_confirm_interrupt_resume_routes() -> None:
    env = FlowEnv()
    try:
        headers = env.headers(env.inheritor_token)
        approved = env.client.post(
            CONFIRM_URL.format(session_id=11),
            json={"action": "approve", "expected_phase": "reviewing"},
            headers=headers,
        )
        assert approved.status_code == 202, approved.text
        assert approved.json()["data"]["action"] == "approve"
        assert approved.json()["data"]["confirmed_by"] == env.inheritor_uid

        modified = env.client.post(
            CONFIRM_URL.format(session_id=11),
            json={
                "action": "modify",
                "expected_phase": "confirming",
                "modifications": {"price_min": "2000.00"},
                "needs_copywriting": True,
            },
            headers=headers,
        )
        assert modified.status_code == 202
        assert modified.json()["data"]["needs_copywriting"] is True

        invalid_confirms = [
            {"action": "modify", "expected_phase": "reviewing"},
            {
                "action": "approve",
                "expected_phase": "reviewing",
                "modifications": {"a": 1},
            },
            {
                "action": "reject",
                "expected_phase": "reviewing",
                "modifications": {"a": 1},
            },
            {"action": "approve", "expected_phase": "queued"},
            {"action": "unknown", "expected_phase": "reviewing"},
        ]
        for payload in invalid_confirms:
            bad = env.client.post(
                CONFIRM_URL.format(session_id=11), json=payload, headers=headers
            )
            assert bad.status_code == 400, payload
            assert bad.json()["code"] == 40001

        interrupted = env.client.post(
            INTERRUPT_URL.format(session_id=11), headers=headers
        )
        assert (
            interrupted.status_code == 200
            and interrupted.json()["data"]["status"] == "interrupted"
        )

        resume_no_key = env.client.post(
            RESUME_URL.format(session_id=11), headers=headers
        )
        assert (
            resume_no_key.status_code == 400 and resume_no_key.json()["code"] == 40001
        )

        resume_headers = env.headers(env.inheritor_token, key="agent-resume-1")
        resumed = env.client.post(
            RESUME_URL.format(session_id=11), headers=resume_headers
        )
        assert (
            resumed.status_code == 202 and resumed.json()["data"]["status"] == "active"
        )
        replay = env.client.post(
            RESUME_URL.format(session_id=11), headers=resume_headers
        )
        assert replay.status_code == 202 and replay.json()["data"]["status"] == "active"
        assert (
            len([call for call in env.agent_service.calls if call[0] == "resume"]) == 1
        )
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 作品分析任务
# ---------------------------------------------------------------------------
def test_create_analysis_task_requires_idempotency_and_replays() -> None:
    env = FlowEnv()
    try:
        payload = {"knowledge_top_k": 3, "expected_status": "draft"}
        missing = env.client.post(
            WORK_ANALYSIS_URL.format(work_id=201),
            json=payload,
            headers=auth_header(env.inheritor_token),
        )
        assert missing.status_code == 400 and missing.json()["code"] == 40001

        headers = env.headers(env.inheritor_token, key="analysis-create-1")
        created = env.client.post(
            WORK_ANALYSIS_URL.format(work_id=201), json=payload, headers=headers
        )
        assert created.status_code == 202, created.text
        data = created.json()["data"]
        assert (
            data["task_id"] == 5
            and data["status"] == "queued"
            and data["phase"] == "queued"
        )
        assert data["result_work_id"] is None and data["error"] is None

        replay = env.client.post(
            WORK_ANALYSIS_URL.format(work_id=201), json=payload, headers=headers
        )
        assert replay.status_code == 202 and replay.json()["data"]["task_id"] == 5
        create_calls = [
            call for call in env.analysis_service.calls if call[0] == "create"
        ]
        assert len(create_calls) == 1
        assert create_calls[0] == (
            "create",
            env.inheritor_uid,
            201,
            "analysis-create-1",
            "draft",
            3,
        )

        conflict = env.client.post(
            WORK_ANALYSIS_URL.format(work_id=201),
            json={"expected_status": "analyzed"},
            headers=headers,
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == 40901
    finally:
        env.close()


def test_create_analysis_task_validation_errors() -> None:
    env = FlowEnv()
    try:
        invalid_payloads = [
            {"knowledge_top_k": 0},
            {"knowledge_top_k": 6},
            {"expected_status": "analyzing"},
            {"expected_status": "draft", "unknown": True},
        ]
        for index, payload in enumerate(invalid_payloads, start=1):
            response = env.client.post(
                WORK_ANALYSIS_URL.format(work_id=201),
                json=payload,
                headers=env.headers(
                    env.inheritor_token, key=f"analysis-invalid-{index}"
                ),
            )
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001

        bad_work = env.client.post(
            WORK_ANALYSIS_URL.format(work_id=0),
            json={},
            headers=env.headers(env.inheritor_token, key="analysis-bad-work"),
        )
        assert bad_work.status_code == 400 and bad_work.json()["code"] == 40001
    finally:
        env.close()


def test_analysis_task_and_result_queries() -> None:
    env = FlowEnv()
    try:
        headers = env.headers(env.inheritor_token)
        task = env.client.get(ANALYSIS_TASK_URL.format(task_id=5), headers=headers)
        assert task.status_code == 200, task.text
        data = task.json()["data"]
        assert (
            data["task_id"] == 5
            and data["status"] == "succeeded"
            and data["phase"] == "completed"
        )
        assert data["progress"] == 1.0 and data["result_work_id"] == 201

        result = env.client.get(WORK_ANALYSIS_URL.format(work_id=201), headers=headers)
        assert result.status_code == 200
        analysis = result.json()["data"]
        assert analysis["work_id"] == 201 and analysis["craft_type_pred"] == "ceramic"
        assert (
            analysis["craft_confidence"] == 0.9
            and analysis["sub_type_pred"] == "blue_and_white"
        )

        bad_id = env.client.get(ANALYSIS_TASK_URL.format(task_id=0), headers=headers)
        assert bad_id.status_code == 400 and bad_id.json()["code"] == 40001

        bad_work = env.client.get(WORK_ANALYSIS_URL.format(work_id=0), headers=headers)
        assert bad_work.status_code == 400 and bad_work.json()["code"] == 40001
    finally:
        env.close()


def test_agent_and_analysis_services_unavailable_without_database() -> None:
    env = FlowEnv()
    try:
        from app.api.agent import get_agent_service
        from app.api.analysis import get_analysis_service

        original_agent = env.app.dependency_overrides.pop(get_agent_service, None)
        original_analysis = env.app.dependency_overrides.pop(get_analysis_service, None)
        client = TestClient(env.app)
        try:
            sessions = client.get(
                SESSIONS_URL, headers=auth_header(env.inheritor_token)
            )
            assert sessions.status_code == 503 and sessions.json()["code"] == 50301

            analysis = client.get(
                WORK_ANALYSIS_URL.format(work_id=201),
                headers=auth_header(env.inheritor_token),
            )
            assert analysis.status_code == 503 and analysis.json()["code"] == 50301
        finally:
            if original_agent is not None:
                env.app.dependency_overrides[get_agent_service] = original_agent
            if original_analysis is not None:
                env.app.dependency_overrides[get_analysis_service] = original_analysis
            client.close()
    finally:
        env.close()
