"""对接意向、回复与通知服务测试（P3-29，接口规范 6.3~6.9 / 8.1~8.2）。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.core.errors import ApiError
from app.schemas.intention import (
    IntentionCreateRequest,
    IntentionReplyCreateRequest,
    IntentionStatusUpdateRequest,
)
from app.schemas.notification import NotificationRecord
from app.services.intentions import (
    BuyerProfileInfo,
    InheritorProfileInfo,
    IntentionRecord,
    IntentionReplyRecord,
    IntentionService,
    IntentionView,
    MatchInfo,
)
from app.services.notifications import NotificationService
from app.services.works import WorkRecord

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _principal(role: str = "buyer", user_id: int = 10):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _payload(**overrides) -> IntentionCreateRequest:
    payload = {
        "message": "希望采购用于文创联名开发",
        "contact_method": "phone",
        "contact_value": "13800138000",
        "quantity": 2,
        "intended_price": "2680.00",
        "expected_delivery_at": "2026-12-30",
    }
    payload.update(overrides)
    return IntentionCreateRequest(**payload)


class InMemoryIntentionStore:
    """与 SQL Store 语义一致的内存实现（同时实现通知查询接口）。"""

    def __init__(self) -> None:
        self.buyers = {
            10: BuyerProfileInfo(
                id=1,
                user_id=10,
                display_name="青瓷研究所",
                buyer_type="brand",
                company_name="青瓷研究所",
                interested_crafts=["ceramic"],
                bio="关注青花瓷",
            ),
            11: BuyerProfileInfo(id=2, user_id=11, display_name="买家二", buyer_type="collector"),
        }
        self.inheritors = {
            20: InheritorProfileInfo(
                id=5,
                user_id=20,
                display_name="张三",
                region="江西景德镇",
                craft_types=["ceramic"],
                is_certified=True,
            ),
            21: InheritorProfileInfo(id=6, user_id=21, display_name="李四", is_certified=True),
        }
        self.works = {
            1: WorkRecord(
                id=1,
                inheritor_id=5,
                inheritor_user_id=20,
                title="青花缠枝莲纹梅瓶",
                craft_type="ceramic",
                sub_type="blue_and_white",
                status="published",
                review_status="not_required",
                display_name="张三",
                is_certified=True,
            ),
            2: WorkRecord(
                id=2,
                inheritor_id=5,
                inheritor_user_id=20,
                title="未发布草稿",
                craft_type="ceramic",
                sub_type="blue_and_white",
                status="draft",
                display_name="张三",
                is_certified=True,
            ),
            3: WorkRecord(
                id=3,
                inheritor_id=6,
                inheritor_user_id=21,
                title="苏绣团扇",
                craft_type="embroidery",
                sub_type="su_xiu",
                status="published",
                display_name="李四",
                is_certified=True,
            ),
        }
        self.matches = {
            7: MatchInfo(id=7, work_id=1, buyer_id=1, status="pending"),
            8: MatchInfo(id=8, work_id=1, buyer_id=2, status="pending"),
            9: MatchInfo(id=9, work_id=2, buyer_id=1, status="rejected"),
        }
        self.intentions: dict[int, IntentionView] = {}
        self.replies: dict[int, list[IntentionReplyRecord]] = {}
        self.notifications: dict[int, NotificationRecord] = {}
        self._intention_id = 1
        self._reply_id = 1
        self._notification_id = 1

    def _insert_notification(self, notification: NotificationRecord | None, now: datetime) -> None:
        if notification is None:
            return
        stored = replace(notification, id=self._notification_id, created_at=now)
        self.notifications[stored.id] = stored
        self._notification_id += 1

    def _view(self, record: IntentionRecord) -> IntentionView:
        buyer = next(item for item in self.buyers.values() if item.id == record.buyer_id)
        inheritor = next(item for item in self.inheritors.values() if item.id == record.inheritor_id)
        return IntentionView(
            **record.__dict__,
            buyer_user_id=buyer.user_id,
            buyer_display_name=buyer.display_name,
            buyer_type=buyer.buyer_type,
            buyer_company_name=buyer.company_name,
            buyer_interested_crafts=list(buyer.interested_crafts),
            buyer_bio=buyer.bio,
            inheritor_user_id=inheritor.user_id,
            inheritor_display_name=inheritor.display_name,
            inheritor_region=inheritor.region,
            inheritor_craft_types=list(inheritor.craft_types),
            inheritor_is_certified=inheritor.is_certified,
            inheritor_avatar_url=inheritor.avatar_url,
        )

    async def get_buyer_profile(self, user_id: int):
        return self.buyers.get(user_id)

    async def get_inheritor_profile(self, user_id: int):
        return self.inheritors.get(user_id)

    async def get_match(self, match_id: int):
        return self.matches.get(match_id)

    async def get_work(self, work_id: int):
        return self.works.get(work_id)

    async def images_for_work(self, work_id: int):
        return []

    async def create_intention(self, record, *, notification, now):
        for existing in self.intentions.values():
            if existing.work_id == record.work_id and existing.buyer_id == record.buyer_id:
                raise ApiError(409, 40902, "您已对该作品提交过对接意向")
        stored = replace(self._view(record), id=self._intention_id, created_at=now, updated_at=now)
        self._intention_id += 1
        self.intentions[stored.id] = stored
        self._insert_notification(notification, now)
        return stored

    async def get_intention(self, intention_id: int):
        return self.intentions.get(intention_id)

    async def list_intentions(self, query):
        items = list(self.intentions.values())
        if query["scope"] == "received":
            items = [item for item in items if item.inheritor_id == query["profile_id"]]
        else:
            items = [item for item in items if item.buyer_id == query["profile_id"]]
        if query.get("status"):
            items = [item for item in items if item.status == query["status"]]
        if query.get("work_id") is not None:
            items = [item for item in items if item.work_id == query["work_id"]]
        reverse = query["sort"] != "created_at_asc"
        items.sort(key=lambda item: (item.created_at, item.id), reverse=reverse)
        total = len(items)
        start = (query["page"] - 1) * query["page_size"]
        return items[start : start + query["page_size"]], total

    async def list_replies(self, intention_id: int):
        return list(self.replies.get(intention_id, []))

    async def add_reply(self, *, intention_id, sender_id, sender_role, message, notification, now):
        stored = IntentionReplyRecord(
            id=self._reply_id,
            intention_id=intention_id,
            sender_id=sender_id,
            sender_role=sender_role,
            message=message,
            created_at=now,
        )
        self._reply_id += 1
        self.replies.setdefault(intention_id, []).append(stored)
        self._insert_notification(notification, now)
        return stored

    async def update_status(
        self,
        *,
        intention_id,
        expected_status,
        new_status,
        reject_reason,
        result,
        closed_at,
        notification,
        now,
    ):
        current = self.intentions[intention_id]
        if current.status != expected_status:
            raise ApiError(409, 40903, "意向状态已变化，请刷新后重试")
        updated = replace(
            current,
            status=new_status,
            reject_reason=reject_reason,
            result=result,
            closed_at=closed_at,
            updated_at=now,
        )
        self.intentions[intention_id] = updated
        self._insert_notification(notification, now)
        return updated

    # 通知查询接口
    async def list_notifications(self, *, user_id, is_read, type, page, page_size):
        items = [item for item in self.notifications.values() if item.user_id == user_id]
        if is_read is not None:
            items = [item for item in items if item.is_read is is_read]
        if type is not None:
            items = [item for item in items if item.type == type]
        items.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        total = len(items)
        start = (page - 1) * page_size
        return items[start : start + page_size], total

    async def count_unread(self, user_id: int):
        return sum(1 for item in self.notifications.values() if item.user_id == user_id and not item.is_read)

    async def get_notification(self, notification_id: int):
        return self.notifications.get(notification_id)

    async def mark_read(self, notification_id: int, *, now: datetime):
        item = self.notifications.get(notification_id)
        if item is None:
            return None
        if item.is_read:
            return item
        updated = replace(item, is_read=True, read_at=now)
        self.notifications[notification_id] = updated
        return updated


def _service(store: InMemoryIntentionStore | None = None) -> tuple[IntentionService, InMemoryIntentionStore]:
    resolved = store or InMemoryIntentionStore()
    return IntentionService(resolved, clock=lambda: NOW), resolved


def test_create_intention_from_work_creates_pending_and_notification() -> None:
    service, store = _service()
    result = asyncio.run(service.create_from_work(_principal(), 1, _payload()))
    assert result["status"] == "pending"
    assert result["match_id"] is None
    assert result["work"]["id"] == 1
    assert result["buyer"]["buyer_id"] == 1
    assert result["inheritor"]["inheritor_id"] == 5
    assert result["intended_price"] == "2680.00"
    assert result["expected_delivery_at"] == "2026-12-30"
    assert result["replies"] == []
    assert len(store.intentions) == 1
    notification = next(iter(store.notifications.values()))
    assert notification.user_id == 20 and notification.type == "match" and not notification.is_read
    assert notification.link == "/interests"


def test_create_intention_rejections_and_duplicate() -> None:
    service, _ = _service()
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_work(_principal(role="inheritor", user_id=20), 1, _payload()))
    assert exc_info.value.code == 40301

    # 未发布作品不可提交
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_work(_principal(), 2, _payload()))
    assert exc_info.value.code == 40903

    # 缺失资源
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_work(_principal(), 999, _payload()))
    assert exc_info.value.code == 40401

    # 期望交付日期早于当天
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_work(_principal(), 1, _payload(expected_delivery_at="2026-12-01")))
    assert exc_info.value.code == 40001

    # 本人作品不可提交（使用买家账号但指向同用户作品）
    store = InMemoryIntentionStore()
    store.works[1] = replace(store.works[1], inheritor_user_id=10)
    service, _ = _service(store)
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_work(_principal(), 1, _payload()))
    assert exc_info.value.code == 40303

    service, _ = _service()
    asyncio.run(service.create_from_work(_principal(), 1, _payload()))
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_work(_principal(), 1, _payload()))
    assert exc_info.value.code == 40902


def test_create_intention_from_match_authorization_and_state() -> None:
    service, _ = _service()
    created = asyncio.run(service.create_from_match(_principal(), 7, _payload()))
    assert created["match_id"] == 7 and created["work_id"] == 1

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_match(_principal(), 8, _payload()))
    assert exc_info.value.code == 40303
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_match(_principal(), 9, _payload()))
    assert exc_info.value.code == 40903
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_from_match(_principal(), 404, _payload()))
    assert exc_info.value.code == 40401


def test_list_received_sent_permissions_and_filters() -> None:
    service, store = _service()
    asyncio.run(service.create_from_work(_principal(), 1, _payload()))
    asyncio.run(
        service.create_from_work(
            _principal(user_id=11), 1, _payload(contact_method="email", contact_value="b@example.com")
        )
    )
    received = asyncio.run(service.list_received(_principal("inheritor", 20), status="pending"))
    assert received["total"] == 2 and len(received["items"]) == 2
    assert all(item["replies"] == [] for item in received["items"])
    filtered = asyncio.run(service.list_received(_principal("inheritor", 20), work_id=1))
    assert filtered["total"] == 2

    sent = asyncio.run(service.list_sent(_principal()))
    assert sent["total"] == 1 and sent["items"][0]["buyer"]["buyer_id"] == 1

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.list_received(_principal("buyer", 10)))
    assert exc_info.value.code == 40301
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.list_received(_principal("inheritor", 20), status="bad"))
    assert exc_info.value.code == 40001
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.list_received(_principal("inheritor", 20), work_id=3))
    assert exc_info.value.code == 40303
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.list_sent(_principal(), work_id=999))
    assert exc_info.value.code == 40401

    # 亲属外其他传承人不能查看收到列表（只返回本人）
    other = asyncio.run(service.list_received(_principal("inheritor", 21)))
    assert other["total"] == 0


def test_detail_replies_and_status_lifecycle_with_notifications() -> None:
    service, store = _service()
    created = asyncio.run(service.create_from_work(_principal(), 1, _payload()))
    intention_id = created["intention_id"]

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.get_detail(_principal("buyer", 11), intention_id))
    assert exc_info.value.code == 40303

    reply = asyncio.run(
        service.add_reply(
            _principal("inheritor", 20), intention_id, IntentionReplyCreateRequest(message="可以先看细节图")
        )
    )
    assert reply["sender_role"] == "inheritor" and reply["sender_id"] == 20
    detail = asyncio.run(service.get_detail(_principal(), intention_id))
    assert len(detail["replies"]) == 1 and detail["replies"][0]["message"] == "可以先看细节图"
    assert detail["message"] == "希望采购用于文创联名开发"

    accepted = asyncio.run(
        service.update_status(
            _principal("inheritor", 20),
            intention_id,
            IntentionStatusUpdateRequest(status="accepted", expected_status="pending"),
        )
    )
    assert accepted["status"] == "accepted" and accepted["replies"][0]["reply_id"] == reply["reply_id"]

    # 已接受不可再拒绝/回复仍可
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.update_status(
                _principal("inheritor", 20),
                intention_id,
                IntentionStatusUpdateRequest(status="rejected", expected_status="pending", reason="暂不合作"),
            )
        )
    assert exc_info.value.code == 40903

    closed = asyncio.run(
        service.update_status(
            _principal("inheritor", 20),
            intention_id,
            IntentionStatusUpdateRequest(status="closed", expected_status="accepted", result="已线下完成定制合作"),
        )
    )
    assert closed["status"] == "closed" and closed["result"] == "已线下完成定制合作"
    assert closed["closed_at"] is not None
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.add_reply(
                _principal("inheritor", 20), intention_id, IntentionReplyCreateRequest(message="关闭后回复")
            )
        )
    assert exc_info.value.code == 40903

    # 通知：创建通知传承人 1 条，回复通知买家 1 条，接受 + 关闭各通知买家 1 条
    buyer_notifications = asyncio.run(
        service._store.list_notifications(user_id=10, is_read=None, type=None, page=1, page_size=20)
    )[0]
    assert [item.title for item in buyer_notifications] == ["对接意向已关闭", "对接意向已接受", "收到新的对接回复"]


def test_status_update_reject_requires_reason_and_permissions() -> None:
    service, store = _service()
    intention_id = asyncio.run(service.create_from_work(_principal(), 1, _payload()))["intention_id"]

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.update_status(
                _principal(), intention_id, IntentionStatusUpdateRequest(status="accepted", expected_status="pending")
            )
        )
    assert exc_info.value.code == 40301
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.update_status(
                _principal("inheritor", 21),
                intention_id,
                IntentionStatusUpdateRequest(status="accepted", expected_status="pending"),
            )
        )
    assert exc_info.value.code == 40303

    rejected = asyncio.run(
        service.update_status(
            _principal("inheritor", 20),
            intention_id,
            IntentionStatusUpdateRequest(status="rejected", expected_status="pending", reason="档期已满"),
        )
    )
    assert rejected["status"] == "rejected" and rejected["result"] is None
    stored = store.intentions[intention_id]
    assert stored.reject_reason == "档期已满" and stored.closed_at is None

    # 管理员可审计处理：接受后由管理员关闭
    second_id = asyncio.run(service.create_from_work(_principal(user_id=11), 1, _payload()))["intention_id"]
    asyncio.run(
        service.update_status(
            _principal("inheritor", 20),
            second_id,
            IntentionStatusUpdateRequest(status="accepted", expected_status="pending"),
        )
    )
    closed = asyncio.run(
        service.update_status(
            _principal("admin", 1),
            second_id,
            IntentionStatusUpdateRequest(status="closed", expected_status="accepted", result="管理员审计关闭"),
        )
    )
    assert closed["status"] == "closed"


def test_notification_service_lists_filters_unread_and_marks_read() -> None:
    service, store = _service()
    first = asyncio.run(service.create_from_work(_principal(), 1, _payload()))
    notification_service = NotificationService(store, clock=lambda: NOW)
    listed = asyncio.run(notification_service.list_notifications(_principal("inheritor", 20)))
    assert listed["total"] == 1 and listed["unread_count"] == 1
    item = listed["items"][0]
    assert item["notification_id"] == 1 and item["is_read"] is False and item["read_at"] is None

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(notification_service.list_notifications(_principal("inheritor", 20), is_read="1"))
    assert exc_info.value.code == 40001
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(notification_service.list_notifications(_principal("inheritor", 20), notification_type="bad"))
    assert exc_info.value.code == 40001

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(notification_service.mark_read(_principal("buyer", 10), item["notification_id"]))
    assert exc_info.value.code == 40303
    read = asyncio.run(notification_service.mark_read(_principal("inheritor", 20), item["notification_id"]))
    assert read["is_read"] is True and read["read_at"] is not None
    again = asyncio.run(notification_service.mark_read(_principal("inheritor", 20), item["notification_id"]))
    assert again["read_at"] == read["read_at"]
    unread = asyncio.run(notification_service.list_notifications(_principal("inheritor", 20)))
    assert unread["unread_count"] == 0
    assert (
        asyncio.run(notification_service.list_notifications(_principal("inheritor", 20), is_read="true"))["total"] == 1
    )
    assert (
        asyncio.run(notification_service.list_notifications(_principal("inheritor", 20), is_read="false"))["total"] == 0
    )
    # 额外意向生成未读通知，未读计数不受已读筛选影响
    asyncio.run(service.create_from_work(_principal(user_id=11), 1, _payload()))
    filtered = asyncio.run(notification_service.list_notifications(_principal("inheritor", 20), is_read="true"))
    assert filtered["total"] == 1 and filtered["unread_count"] == 1
    assert first["status"] == "pending"
