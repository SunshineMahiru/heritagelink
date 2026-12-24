"""对接意向与通知接口自动化用例（P4-03，接口规范 6.3~6.9 / 8.1~8.2）。

覆盖 AC-08 与通知：买家从作品/匹配发起意向、幂等与重复约束、意向列表/详情/回复/状态流转，
以及双方通知的列表、已读与权限隔离。
"""

from __future__ import annotations

from api_support import auth_header
from fastapi.testclient import TestClient
from flow_support import FlowEnv, intention_request

WORKS_INTEREST_URL = "/api/v1/market/works/{work_id}/interests"
MATCH_INTEREST_URL = "/api/v1/market/matches/{match_id}/interest"
RECEIVED_URL = "/api/v1/market/interests/received"
SENT_URL = "/api/v1/market/interests/sent"
DETAIL_URL = "/api/v1/market/interests/{intention_id}"
REPLIES_URL = "/api/v1/market/interests/{intention_id}/replies"
STATUS_URL = "/api/v1/market/interests/{intention_id}/status"
NOTIFICATIONS_URL = "/api/v1/notifications"
READ_URL = "/api/v1/notifications/{notification_id}/read"


def _create_intention(
    env: FlowEnv, *, key: str = "intent-create-1", work_id: int = 201, **overrides
) -> dict:
    response = env.client.post(
        WORKS_INTEREST_URL.format(work_id=work_id),
        json=intention_request(**overrides),
        headers=env.headers(env.buyer_token, key=key),
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


# ---------------------------------------------------------------------------
# 认证与权限异常
# ---------------------------------------------------------------------------
def test_intention_routes_require_authentication() -> None:
    env = FlowEnv()
    try:
        for method, url, body in (
            ("POST", WORKS_INTEREST_URL.format(work_id=201), intention_request()),
            ("POST", MATCH_INTEREST_URL.format(match_id=7), intention_request()),
            ("GET", SENT_URL, None),
            ("GET", RECEIVED_URL, None),
            ("GET", DETAIL_URL.format(intention_id=1), None),
            ("POST", REPLIES_URL.format(intention_id=1), {"message": "你好"}),
            (
                "PATCH",
                STATUS_URL.format(intention_id=1),
                {"status": "accepted", "expected_status": "pending"},
            ),
            ("GET", NOTIFICATIONS_URL, None),
            ("PUT", READ_URL.format(notification_id=1), None),
        ):
            response = env.client.request(method, url, json=body)
            assert response.status_code == 401, url
            assert response.json()["code"] == 40101
    finally:
        env.close()


def test_inheritor_cannot_create_intention_and_buyer_cannot_query_received() -> None:
    env = FlowEnv()
    try:
        as_inheritor = env.client.post(
            WORKS_INTEREST_URL.format(work_id=201),
            json=intention_request(),
            headers=env.headers(env.inheritor_token, key="intent-inheritor-1"),
        )
        assert as_inheritor.status_code == 403 and as_inheritor.json()["code"] == 40301

        as_buyer = env.client.get(RECEIVED_URL, headers=env.headers(env.buyer_token))
        assert as_buyer.status_code == 403 and as_buyer.json()["code"] == 40301

        detail = env.client.get(
            DETAIL_URL.format(intention_id=999),
            headers=env.headers(env.buyer_token),
        )
        assert detail.status_code == 404 and detail.json()["code"] == 40401
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 创建意向
# ---------------------------------------------------------------------------
def test_create_intention_from_work_creates_pending_and_notification() -> None:
    env = FlowEnv()
    try:
        headers = env.headers(env.buyer_token, key="intent-work-1")
        created = env.client.post(
            WORKS_INTEREST_URL.format(work_id=201),
            json=intention_request(),
            headers=headers,
        )
        assert created.status_code == 201, created.text
        data = created.json()["data"]
        assert data["intention_id"] == 1
        assert data["work_id"] == 201 and data["status"] == "pending"
        assert data["work"]["title"] == "青花缠枝莲纹梅瓶"
        assert data["quantity"] == 2 and data["intended_price"] == "2680.00"
        assert data["expected_delivery_at"] == "2026-12-30"

        replay = env.client.post(
            WORKS_INTEREST_URL.format(work_id=201),
            json=intention_request(),
            headers=headers,
        )
        assert replay.status_code == 201
        assert replay.json()["data"]["intention_id"] == data["intention_id"]
        assert len(env.intention_store.intentions) == 1
        assert len(env.intention_store.notifications) == 1
        notification = next(iter(env.intention_store.notifications.values()))
        assert (
            notification.user_id == env.inheritor_uid and notification.type == "match"
        )

        conflict = env.client.post(
            WORKS_INTEREST_URL.format(work_id=201),
            json=intention_request(message="不同载荷"),
            headers=headers,
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == 40901

        duplicate = env.client.post(
            WORKS_INTEREST_URL.format(work_id=201),
            json=intention_request(),
            headers=env.headers(env.buyer_token, key="intent-work-2"),
        )
        assert duplicate.status_code == 409 and duplicate.json()["code"] == 40902
        assert len(env.intention_store.intentions) == 1
    finally:
        env.close()


def test_create_intention_from_work_work_state_guards() -> None:
    env = FlowEnv()
    try:
        draft_with_key = env.client.post(
            WORKS_INTEREST_URL.format(work_id=202),
            json=intention_request(),
            headers=env.headers(env.buyer_token, key="intent-draft-1"),
        )
        assert (
            draft_with_key.status_code == 409 and draft_with_key.json()["code"] == 40903
        )

        missing = env.client.post(
            WORKS_INTEREST_URL.format(work_id=9999),
            json=intention_request(),
            headers=env.headers(env.buyer_token, key="intent-missing-1"),
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401

        # 已下架作品不可提交意向
        env.intention_store.works[201] = env.intention_store.works[201].__class__(
            **{**env.intention_store.works[201].__dict__, "status": "archived"}
        )
        archived = env.client.post(
            WORKS_INTEREST_URL.format(work_id=201),
            json=intention_request(),
            headers=env.headers(env.buyer_token, key="intent-archived-1"),
        )
        assert archived.status_code == 409 and archived.json()["code"] == 40903
    finally:
        env.close()


def test_create_intention_from_match_and_authorization() -> None:
    env = FlowEnv()
    try:
        created = env.client.post(
            MATCH_INTEREST_URL.format(match_id=7),
            json=intention_request(),
            headers=env.headers(env.buyer_token, key="intent-match-1"),
        )
        assert created.status_code == 201, created.text
        assert created.json()["data"]["match_id"] == 7

        # 匹配 8 属于另一位买家
        foreign = env.client.post(
            MATCH_INTEREST_URL.format(match_id=8),
            json=intention_request(),
            headers=env.headers(env.buyer_token, key="intent-match-foreign-1"),
        )
        assert foreign.status_code == 403 and foreign.json()["code"] == 40303

        missing = env.client.post(
            MATCH_INTEREST_URL.format(match_id=999),
            json=intention_request(),
            headers=env.headers(env.buyer_token, key="intent-match-missing-1"),
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401

        rejected = env.client.post(
            MATCH_INTEREST_URL.format(match_id=9),
            json=intention_request(),
            headers=env.headers(env.buyer_token, key="intent-match-rejected-1"),
        )
        assert rejected.status_code == 409 and rejected.json()["code"] == 40903
    finally:
        env.close()


def test_create_intention_validation_errors() -> None:
    env = FlowEnv()
    try:
        missing_key = env.client.post(
            WORKS_INTEREST_URL.format(work_id=201),
            json=intention_request(),
            headers=auth_header(env.buyer_token),
        )
        assert missing_key.status_code == 400 and missing_key.json()["code"] == 40001

        invalid_payloads = [
            intention_request(message="   "),
            intention_request(message="x" * 1001),
            intention_request(contact_method="fax"),
            intention_request(contact_method="phone", contact_value="12345"),
            intention_request(contact_method="email", contact_value="not-an-email"),
            intention_request(contact_method="wechat", contact_value=""),
            intention_request(quantity=0),
            intention_request(quantity=100001),
            intention_request(intended_price="-1"),
            intention_request(intended_price="1.234"),
            intention_request(intended_price="100000000.00"),
            intention_request(expected_delivery_at="2026-12-01"),
            intention_request(expected_delivery_at="not-a-date"),
            {**intention_request(), "extra": True},
        ]
        for index, payload in enumerate(invalid_payloads, start=1):
            response = env.client.post(
                WORKS_INTEREST_URL.format(work_id=201),
                json=payload,
                headers=env.headers(env.buyer_token, key=f"intent-invalid-{index}"),
            )
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001
            assert response.json()["errors"], payload
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 查询、回复与状态流转
# ---------------------------------------------------------------------------
def test_intention_list_detail_and_reply_flow() -> None:
    env = FlowEnv()
    try:
        created = _create_intention(env)
        intention_id = created["intention_id"]

        sent = env.client.get(SENT_URL, headers=env.headers(env.buyer_token))
        assert sent.status_code == 200
        assert sent.json()["data"]["total"] == 1
        assert sent.json()["data"]["items"][0]["intention_id"] == intention_id

        buyer_detail = env.client.get(
            DETAIL_URL.format(intention_id=intention_id),
            headers=env.headers(env.buyer_token),
        )
        assert (
            buyer_detail.status_code == 200
            and buyer_detail.json()["data"]["replies"] == []
        )

        inherited = env.client.get(
            RECEIVED_URL,
            params={"work_id": 201, "status": "pending"},
            headers=env.headers(env.inheritor_token),
        )
        assert inherited.status_code == 200 and inherited.json()["data"]["total"] == 1

        # 非参与者买家与另一位传承人都不可见
        for token in (env.other_buyer_token, env.other_inheritor_token):
            denied = env.client.get(
                DETAIL_URL.format(intention_id=intention_id), headers=env.headers(token)
            )
            assert denied.status_code == 403 and denied.json()["code"] == 40303

        empty_reply = env.client.post(
            REPLIES_URL.format(intention_id=intention_id),
            json={"message": "   "},
            headers=env.headers(env.inheritor_token),
        )
        assert empty_reply.status_code == 400 and empty_reply.json()["code"] == 40001

        reply = env.client.post(
            REPLIES_URL.format(intention_id=intention_id),
            json={"message": "欢迎到工作室看实物"},
            headers=env.headers(env.inheritor_token),
        )
        assert reply.status_code == 201, reply.text
        assert reply.json()["data"]["sender_role"] == "inheritor"
        assert reply.json()["data"]["message"] == "欢迎到工作室看实物"

        foreign_reply = env.client.post(
            REPLIES_URL.format(intention_id=intention_id),
            json={"message": "越权回复"},
            headers=env.headers(env.other_buyer_token),
        )
        assert (
            foreign_reply.status_code == 403 and foreign_reply.json()["code"] == 40303
        )

        missing_reply = env.client.post(
            REPLIES_URL.format(intention_id=999),
            json={"message": "不存在"},
            headers=env.headers(env.buyer_token),
        )
        assert (
            missing_reply.status_code == 404 and missing_reply.json()["code"] == 40401
        )

        after_reply = env.client.get(
            DETAIL_URL.format(intention_id=intention_id),
            headers=env.headers(env.buyer_token),
        )
        assert len(after_reply.json()["data"]["replies"]) == 1
    finally:
        env.close()


def test_intention_status_lifecycle_and_permission_guards() -> None:
    env = FlowEnv()
    try:
        created = _create_intention(env)
        intention_id = created["intention_id"]
        inheritor_headers = env.headers(env.inheritor_token)

        buyer_cannot_update = env.client.patch(
            STATUS_URL.format(intention_id=intention_id),
            json={"status": "accepted", "expected_status": "pending"},
            headers=env.headers(env.buyer_token),
        )
        assert (
            buyer_cannot_update.status_code == 403
            and buyer_cannot_update.json()["code"] == 40301
        )

        foreign_update = env.client.patch(
            STATUS_URL.format(intention_id=intention_id),
            json={"status": "accepted", "expected_status": "pending"},
            headers=env.headers(env.other_inheritor_token),
        )
        assert (
            foreign_update.status_code == 403 and foreign_update.json()["code"] == 40303
        )

        bad_payloads = [
            {
                "status": "accepted",
                "expected_status": "pending",
                "reason": "不允许带原因",
            },
            {"status": "rejected", "expected_status": "pending"},
            {
                "status": "rejected",
                "expected_status": "accepted",
                "reason": "状态不匹配",
            },
            {"status": "closed", "expected_status": "accepted"},
            {
                "status": "closed",
                "expected_status": "accepted",
                "result": "结果",
                "reason": "不该带原因",
            },
            {"status": "pending", "expected_status": "pending"},
        ]
        for payload in bad_payloads:
            response = env.client.patch(
                STATUS_URL.format(intention_id=intention_id),
                json=payload,
                headers=inheritor_headers,
            )
            assert response.status_code == 400, payload
            assert response.json()["code"] == 40001

        accepted = env.client.patch(
            STATUS_URL.format(intention_id=intention_id),
            json={"status": "accepted", "expected_status": "pending"},
            headers=inheritor_headers,
        )
        assert (
            accepted.status_code == 200
            and accepted.json()["data"]["status"] == "accepted"
        )

        repeated = env.client.patch(
            STATUS_URL.format(intention_id=intention_id),
            json={"status": "accepted", "expected_status": "pending"},
            headers=inheritor_headers,
        )
        assert repeated.status_code == 409 and repeated.json()["code"] == 40903

        closed = env.client.patch(
            STATUS_URL.format(intention_id=intention_id),
            json={
                "status": "closed",
                "expected_status": "accepted",
                "result": "已达成合作",
            },
            headers=inheritor_headers,
        )
        assert closed.status_code == 200
        assert closed.json()["data"]["status"] == "closed"
        assert closed.json()["data"]["result"] == "已达成合作"

        closed_reply = env.client.post(
            REPLIES_URL.format(intention_id=intention_id),
            json={"message": "关闭后仍尝试回复"},
            headers=env.headers(env.buyer_token),
        )
        assert closed_reply.status_code == 409 and closed_reply.json()["code"] == 40903

        missing = env.client.patch(
            STATUS_URL.format(intention_id=999),
            json={"status": "accepted", "expected_status": "pending"},
            headers=inheritor_headers,
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401
    finally:
        env.close()


def test_intention_reject_flow_and_list_validation() -> None:
    env = FlowEnv()
    try:
        created = _create_intention(env, key="intent-reject-1")
        intention_id = created["intention_id"]
        other_created = _create_intention(env, key="intent-reject-2", work_id=203)
        assert other_created["intention_id"] != intention_id

        seller_headers = env.headers(env.inheritor_token)
        rejected = env.client.patch(
            STATUS_URL.format(intention_id=intention_id),
            json={
                "status": "rejected",
                "expected_status": "pending",
                "reason": "暂不接定制",
            },
            headers=seller_headers,
        )
        assert rejected.status_code == 200
        assert rejected.json()["data"]["status"] == "rejected"
        assert (
            env.intention_store.intentions[intention_id].reject_reason == "暂不接定制"
        )

        received = env.client.get(
            RECEIVED_URL,
            params={"status": "rejected", "sort": "created_at_asc"},
            headers=seller_headers,
        )
        assert received.status_code == 200 and received.json()["data"]["total"] == 1

        for params in (
            {"status": "unknown"},
            {"sort": "random"},
            {"page": 0},
            {"page_size": 101},
            {"work_id": 0},
        ):
            bad = env.client.get(RECEIVED_URL, params=params, headers=seller_headers)
            assert bad.status_code == 400, params
            assert bad.json()["code"] == 40001

        foreign_work_filter = env.client.get(
            RECEIVED_URL, params={"work_id": 203}, headers=seller_headers
        )
        assert (
            foreign_work_filter.status_code == 403
            and foreign_work_filter.json()["code"] == 40303
        )

        sent_bad_sort = env.client.get(
            SENT_URL, params={"sort": "random"}, headers=env.headers(env.buyer_token)
        )
        assert (
            sent_bad_sort.status_code == 400 and sent_bad_sort.json()["code"] == 40001
        )

        missing_work_filter = env.client.get(
            SENT_URL, params={"work_id": 9999}, headers=env.headers(env.buyer_token)
        )
        assert (
            missing_work_filter.status_code == 404
            and missing_work_filter.json()["code"] == 40401
        )
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 通知
# ---------------------------------------------------------------------------
def test_notification_list_filter_read_and_permissions() -> None:
    env = FlowEnv()
    try:
        _create_intention(env, key="intent-notify-1")
        inheritor_headers = env.headers(env.inheritor_token)

        for params in (
            {"is_read": "1"},
            {"is_read": "unknown"},
            {"type": "unknown"},
            {"page": 0},
            {"page_size": 101},
        ):
            bad = env.client.get(
                NOTIFICATIONS_URL, params=params, headers=inheritor_headers
            )
            assert bad.status_code == 400, params
            assert bad.json()["code"] == 40001

        listed = env.client.get(
            NOTIFICATIONS_URL,
            params={"is_read": "false", "type": "match"},
            headers=inheritor_headers,
        )
        assert listed.status_code == 200, listed.text
        payload = listed.json()["data"]
        assert payload["unread_count"] == 1 and payload["total"] == 1
        notification_id = payload["items"][0]["notification_id"]
        assert payload["items"][0]["is_read"] is False

        buyer_cannot_read = env.client.put(
            READ_URL.format(notification_id=notification_id),
            headers=env.headers(env.buyer_token),
        )
        assert (
            buyer_cannot_read.status_code == 403
            and buyer_cannot_read.json()["code"] == 40303
        )

        read = env.client.put(
            READ_URL.format(notification_id=notification_id), headers=inheritor_headers
        )
        assert read.status_code == 200 and read.json()["data"]["is_read"] is True
        read_at = read.json()["data"]["read_at"]

        again = env.client.put(
            READ_URL.format(notification_id=notification_id), headers=inheritor_headers
        )
        assert again.status_code == 200 and again.json()["data"]["read_at"] == read_at

        unread = env.client.get(NOTIFICATIONS_URL, headers=inheritor_headers)
        assert unread.json()["data"]["unread_count"] == 0

        missing = env.client.put(
            READ_URL.format(notification_id=9999), headers=inheritor_headers
        )
        assert missing.status_code == 404 and missing.json()["code"] == 40401
    finally:
        env.close()


def test_notifications_return_service_unavailable_without_database() -> None:
    env = FlowEnv()
    try:
        from app.api.notifications import get_notification_service

        original = env.app.dependency_overrides.pop(get_notification_service, None)
        client = TestClient(env.app)
        try:
            response = client.get(
                NOTIFICATIONS_URL, headers=auth_header(env.inheritor_token)
            )
            assert response.status_code == 503 and response.json()["code"] == 50301
        finally:
            if original is not None:
                env.app.dependency_overrides[get_notification_service] = original
            client.close()
    finally:
        env.close()
