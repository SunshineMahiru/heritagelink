"""对接意向与通知接口路由测试（P3-29，接口规范 6.3~6.9 / 8.1~8.2）。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.auth import get_current_principal
from app.api.intentions import get_intention_service
from app.api.notifications import get_notification_service
from app.core.config import Settings
from app.main import create_app
from app.services.intentions import IntentionService
from app.services.notifications import NotificationService
from tests.test_intentions import NOW, InMemoryIntentionStore, _principal, _service


def _client(service: IntentionService, store: InMemoryIntentionStore, *, principal=None):
    app = create_app(Settings(_env_file=None, app_env="test", jwt_secret_key="test-secret"))
    holder = {"principal": principal or _principal()}
    notification_service = NotificationService(store, clock=lambda: NOW)
    app.dependency_overrides[get_intention_service] = lambda: service
    app.dependency_overrides[get_notification_service] = lambda: notification_service
    app.dependency_overrides[get_current_principal] = lambda: holder["principal"]
    return TestClient(app), holder


def _body(**overrides):
    payload = {
        "message": "希望采购用于品牌联名",
        "contact_method": "phone",
        "contact_value": "13800138000",
        "quantity": 1,
        "intended_price": "2600.00",
        "expected_delivery_at": "2026-12-30",
    }
    payload.update(overrides)
    return payload


def test_intention_create_requires_idempotency_and_replays() -> None:
    service, store = _service()
    client, _ = _client(service, store)
    missing = client.post("/api/v1/market/works/1/interests", json=_body())
    assert missing.status_code == 400 and missing.json()["code"] == 40001

    headers = {"Idempotency-Key": "intent-key-1"}
    created = client.post("/api/v1/market/works/1/interests", json=_body(), headers=headers)
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    assert data["status"] == "pending" and data["work_id"] == 1
    assert data["work"]["title"] == "青花缠枝莲纹梅瓶"

    replayed = client.post("/api/v1/market/works/1/interests", json=_body(), headers=headers)
    assert replayed.status_code == 201
    assert replayed.json()["data"]["intention_id"] == data["intention_id"]
    assert len(store.intentions) == 1 and len(store.notifications) == 1

    conflict = client.post("/api/v1/market/works/1/interests", json=_body(message="不同载荷"), headers=headers)
    assert conflict.status_code == 409 and conflict.json()["code"] == 40901

    duplicate = client.post(
        "/api/v1/market/works/1/interests", json=_body(), headers={"Idempotency-Key": "intent-key-2"}
    )
    assert duplicate.status_code == 409 and duplicate.json()["code"] == 40902


def test_intention_validation_and_match_route() -> None:
    service, store = _service()
    client, _ = _client(service, store)
    headers = {"Idempotency-Key": "intent-key-match"}
    invalid = client.post(
        "/api/v1/market/matches/7/interest",
        json=_body(contact_method="phone", contact_value="12345"),
        headers=headers,
    )
    assert invalid.status_code == 400 and invalid.json()["code"] == 40001
    errors = invalid.json()["errors"]
    assert any(item["field"] == "body" for item in errors)

    created = client.post("/api/v1/market/matches/7/interest", json=_body(), headers=headers)
    assert created.status_code == 201, created.text
    assert created.json()["data"]["match_id"] == 7


def test_intention_list_detail_reply_and_status_routes() -> None:
    service, store = _service()
    client, holder = _client(service, store)
    created = client.post(
        "/api/v1/market/works/1/interests", json=_body(), headers={"Idempotency-Key": "intent-key-list"}
    )
    assert created.status_code == 201
    intention_id = created.json()["data"]["intention_id"]

    # 买家查询发出列表与详情
    sent = client.get("/api/v1/market/interests/sent", params={"status": "pending"})
    assert sent.status_code == 200 and sent.json()["data"]["total"] == 1
    detail = client.get(f"/api/v1/market/interests/{intention_id}")
    assert detail.status_code == 200 and detail.json()["data"]["replies"] == []
    bad_status = client.get("/api/v1/market/interests/sent", params={"status": "unknown"})
    assert bad_status.status_code == 400 and bad_status.json()["code"] == 40001

    # 传承人查看收到列表、回复、接受
    holder["principal"] = _principal("inheritor", 20)
    received = client.get("/api/v1/market/interests/received", params={"work_id": 1})
    assert received.status_code == 200 and received.json()["data"]["total"] == 1
    reply = client.post(f"/api/v1/market/interests/{intention_id}/replies", json={"message": "欢迎到工作室看实物"})
    assert reply.status_code == 201 and reply.json()["data"]["sender_role"] == "inheritor"
    accepted = client.patch(
        f"/api/v1/market/interests/{intention_id}/status",
        json={"status": "accepted", "expected_status": "pending"},
    )
    assert accepted.status_code == 200 and accepted.json()["data"]["status"] == "accepted"
    assert len(accepted.json()["data"]["replies"]) == 1

    # 重复接受 -> 40903；关闭缺少 result -> 40001
    repeated = client.patch(
        f"/api/v1/market/interests/{intention_id}/status",
        json={"status": "accepted", "expected_status": "pending"},
    )
    assert repeated.status_code == 409 and repeated.json()["code"] == 40903
    missing_result = client.patch(
        f"/api/v1/market/interests/{intention_id}/status",
        json={"status": "closed", "expected_status": "accepted"},
    )
    assert missing_result.status_code == 400 and missing_result.json()["code"] == 40001
    closed = client.patch(
        f"/api/v1/market/interests/{intention_id}/status",
        json={"status": "closed", "expected_status": "accepted", "result": "已达成合作"},
    )
    assert closed.status_code == 200 and closed.json()["data"]["status"] == "closed"


def test_intention_permission_errors_on_routes() -> None:
    service, store = _service()
    client, holder = _client(service, store)
    created = client.post(
        "/api/v1/market/works/1/interests", json=_body(), headers={"Idempotency-Key": "intent-key-perm"}
    )
    intention_id = created.json()["data"]["intention_id"]

    # 非参与者买家查看详情
    holder["principal"] = _principal("buyer", 11)
    forbidden_detail = client.get(f"/api/v1/market/interests/{intention_id}")
    assert forbidden_detail.status_code == 403 and forbidden_detail.json()["code"] == 40303
    # 买家访问收到列表
    forbidden_received = client.get("/api/v1/market/interests/received")
    assert forbidden_received.status_code == 403 and forbidden_received.json()["code"] == 40301
    # 其他传承人改状态
    holder["principal"] = _principal("inheritor", 21)
    forbidden_update = client.patch(
        f"/api/v1/market/interests/{intention_id}/status",
        json={"status": "accepted", "expected_status": "pending"},
    )
    assert forbidden_update.status_code == 403 and forbidden_update.json()["code"] == 40303


def test_notification_routes_filter_read_and_permissions() -> None:
    service, store = _service()
    client, holder = _client(service, store, principal=_principal("inheritor", 20))
    created = client.post(
        "/api/v1/market/works/1/interests",
        json=_body(),
        headers={"Idempotency-Key": "intent-key-notify"},
        # 创建动作以买家身份执行
    )
    assert created.status_code == 403  # 当前已是传承人，不能提交意向
    holder["principal"] = _principal()
    created = client.post(
        "/api/v1/market/works/1/interests", json=_body(), headers={"Idempotency-Key": "intent-key-notify"}
    )
    assert created.status_code == 201

    holder["principal"] = _principal("inheritor", 20)
    bad_bool = client.get("/api/v1/notifications", params={"is_read": "1"})
    assert bad_bool.status_code == 400 and bad_bool.json()["code"] == 40001
    bad_type = client.get("/api/v1/notifications", params={"type": "bad"})
    assert bad_type.status_code == 400 and bad_type.json()["code"] == 40001

    listed = client.get("/api/v1/notifications", params={"is_read": "false", "type": "match"})
    assert listed.status_code == 200
    data = listed.json()["data"]
    assert data["unread_count"] == 1 and data["total"] == 1 and data["items"][0]["is_read"] is False
    notification_id = data["items"][0]["notification_id"]

    # 其他用户不能标记已读
    holder["principal"] = _principal("buyer", 10)
    forbidden = client.put(f"/api/v1/notifications/{notification_id}/read")
    assert forbidden.status_code == 403 and forbidden.json()["code"] == 40303
    holder["principal"] = _principal("inheritor", 20)
    read = client.put(f"/api/v1/notifications/{notification_id}/read")
    assert read.status_code == 200 and read.json()["data"]["is_read"] is True
    read_at = read.json()["data"]["read_at"]
    again = client.put(f"/api/v1/notifications/{notification_id}/read")
    assert again.status_code == 200 and again.json()["data"]["read_at"] == read_at
    missing = client.put("/api/v1/notifications/9999/read")
    assert missing.status_code == 404 and missing.json()["code"] == 40401
    unread = client.get("/api/v1/notifications")
    assert unread.json()["data"]["unread_count"] == 0
