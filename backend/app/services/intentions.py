"""对接意向与回复服务（P3-29，接口规范 6.3~6.9）。

- 仅买家可提交意向，``inheritor_id`` 由作品或匹配记录服务端推导；
- 同一买家对同一作品仅保留一条当前意向，重复提交返回 40902；
- 状态仅允许 pending → accepted / rejected → closed，``expected_status`` 不匹配返回 40903；
- 创建意向、回复与状态变更均在同一事务内写入对应通知（match / message）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from app.core.errors import ApiError
from app.core.permissions import is_public_work, require_buyer, require_owner
from app.schemas.intention import (
    INTENTION_STATUSES,
    IntentionCreateRequest,
    IntentionReplyCreateRequest,
    IntentionStatusUpdateRequest,
)
from app.schemas.notification import NotificationRecord
from app.services.works import WorkImageRecord, WorkRecord, format_decimal, format_time, serialize_work

INTENTION_SORTS = {
    "created_at_desc": "created_at DESC, id DESC",
    "updated_at_desc": "updated_at DESC, id DESC",
    "created_at_asc": "created_at ASC, id ASC",
}


@dataclass
class BuyerProfileInfo:
    id: int
    user_id: int
    display_name: str
    buyer_type: str
    company_name: str | None = None
    interested_crafts: list[str] = field(default_factory=list)
    bio: str | None = None


@dataclass
class InheritorProfileInfo:
    id: int
    user_id: int
    display_name: str
    avatar_url: str | None = None
    region: str | None = None
    craft_types: list[str] = field(default_factory=list)
    is_certified: bool = False


@dataclass
class MatchInfo:
    id: int
    work_id: int
    buyer_id: int
    status: str


@dataclass
class IntentionRecord:
    id: int
    work_id: int | None
    buyer_id: int
    inheritor_id: int
    match_id: int | None
    custom_request_id: int | None
    message: str
    contact_method: str
    contact_value: str
    quantity: int | None
    intended_price: Decimal | None
    expected_delivery_at: date | None
    status: str
    reject_reason: str | None
    result: str | None
    closed_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


@dataclass
class IntentionView(IntentionRecord):
    buyer_user_id: int = 0
    buyer_display_name: str = ""
    buyer_type: str = "other"
    buyer_company_name: str | None = None
    buyer_interested_crafts: list[str] = field(default_factory=list)
    buyer_bio: str | None = None
    inheritor_user_id: int = 0
    inheritor_display_name: str = ""
    inheritor_region: str | None = None
    inheritor_craft_types: list[str] = field(default_factory=list)
    inheritor_is_certified: bool = False
    inheritor_avatar_url: str | None = None


@dataclass
class IntentionReplyRecord:
    id: int
    intention_id: int
    sender_id: int
    sender_role: str
    message: str
    created_at: datetime | None


def serialize_reply(record: IntentionReplyRecord) -> dict[str, Any]:
    return {
        "reply_id": record.id,
        "intention_id": record.intention_id,
        "sender_id": record.sender_id,
        "sender_role": record.sender_role,
        "message": record.message,
        "created_at": format_time(record.created_at),
    }


class IntentionStore(Protocol):
    async def get_buyer_profile(self, user_id: int) -> BuyerProfileInfo | None: ...

    async def get_inheritor_profile(self, user_id: int) -> InheritorProfileInfo | None: ...

    async def get_match(self, match_id: int) -> MatchInfo | None: ...

    async def get_work(self, work_id: int) -> WorkRecord | None: ...

    async def images_for_work(self, work_id: int) -> list[WorkImageRecord]: ...

    async def create_intention(
        self, record: IntentionRecord, *, notification: NotificationRecord | None, now: datetime
    ) -> IntentionView: ...

    async def get_intention(self, intention_id: int) -> IntentionView | None: ...

    async def list_intentions(self, query: dict[str, Any]) -> tuple[list[IntentionView], int]: ...

    async def list_replies(self, intention_id: int) -> list[IntentionReplyRecord]: ...

    async def add_reply(
        self,
        *,
        intention_id: int,
        sender_id: int,
        sender_role: str,
        message: str,
        notification: NotificationRecord | None,
        now: datetime,
    ) -> IntentionReplyRecord: ...

    async def update_status(
        self,
        *,
        intention_id: int,
        expected_status: str,
        new_status: str,
        reject_reason: str | None,
        result: str | None,
        closed_at: datetime | None,
        notification: NotificationRecord | None,
        now: datetime,
    ) -> IntentionView: ...


class IntentionService:
    def __init__(
        self,
        store: IntentionStore,
        *,
        clock: Callable[[], datetime] | None = None,
        timezone_name: str = "Asia/Shanghai",
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._tz = ZoneInfo(timezone_name)

    # ------------------------------------------------------------------ 权限与公共组装
    async def _buyer(self, principal: Any) -> BuyerProfileInfo:
        require_buyer(principal)
        profile = await self._store.get_buyer_profile(principal.user.id)
        if profile is None:
            raise ApiError(403, 40303, "买家档案不存在")
        return profile

    async def _inheritor(self, principal: Any) -> InheritorProfileInfo:
        if principal.user.role == "admin":
            raise ApiError(403, 40301, "管理员仅可审计处理意向")
        if principal.user.role != "inheritor":
            raise ApiError(403, 40301, "当前角色无权执行该操作")
        profile = await self._store.get_inheritor_profile(principal.user.id)
        if profile is None:
            raise ApiError(403, 40302, "传承人档案不存在或认证状态不满足要求")
        return profile

    def _validate_creation_payload(self, payload: IntentionCreateRequest) -> None:
        today = self._clock().astimezone(self._tz).date()
        if payload.expected_delivery_at is not None and payload.expected_delivery_at < today:
            raise ApiError(
                400,
                40001,
                "参数校验失败",
                errors=[
                    {
                        "field": "body.expected_delivery_at",
                        "code": "value_error",
                        "message": "期望交付日期不得早于当天",
                    }
                ],
            )

    async def _serialize(
        self,
        record: IntentionView,
        *,
        include_replies: bool,
        work_cache: dict[int, tuple[WorkRecord, list[WorkImageRecord]] | None] | None = None,
    ) -> dict[str, Any]:
        work_payload = None
        if record.work_id is not None:
            if work_cache is not None and record.work_id in work_cache:
                cached = work_cache[record.work_id]
            else:
                work = await self._store.get_work(record.work_id)
                if work is None or work.deleted_at is not None:
                    cached = None
                else:
                    cached = (work, await self._store.images_for_work(record.work_id))
                if work_cache is not None:
                    work_cache[record.work_id] = cached
            if cached is not None:
                work_payload = serialize_work(cached[0], cached[1], detail=False)
        replies: list[dict[str, Any]] = []
        if include_replies:
            replies = [serialize_reply(item) for item in await self._store.list_replies(record.id)]
        return {
            "intention_id": record.id,
            "match_id": record.match_id,
            "custom_request_id": record.custom_request_id,
            "work_id": record.work_id,
            "work": work_payload,
            "buyer": {
                "buyer_id": record.buyer_id,
                "display_name": record.buyer_display_name,
                "buyer_type": record.buyer_type,
                "company_name": record.buyer_company_name,
                "interested_crafts": list(record.buyer_interested_crafts),
                "bio": record.buyer_bio,
            },
            "inheritor": {
                "inheritor_id": record.inheritor_id,
                "display_name": record.inheritor_display_name,
                "avatar_url": record.inheritor_avatar_url,
                "region": record.inheritor_region,
                "craft_types": list(record.inheritor_craft_types),
                "is_certified": bool(record.inheritor_is_certified),
            },
            "message": record.message,
            "contact_method": record.contact_method,
            "contact_value": record.contact_value,
            "quantity": record.quantity,
            "intended_price": format_decimal(record.intended_price),
            "expected_delivery_at": record.expected_delivery_at.isoformat() if record.expected_delivery_at else None,
            "status": record.status,
            "result": record.result,
            "replies": replies,
            "created_at": format_time(record.created_at),
            "updated_at": format_time(record.updated_at),
            "closed_at": format_time(record.closed_at),
        }

    @staticmethod
    def _new_notification(
        *, user_id: int, title: str, content: str, notification_type: str, link: str, now: datetime
    ) -> NotificationRecord:
        return NotificationRecord(
            id=0,
            user_id=user_id,
            title=title,
            content=content,
            type=notification_type,
            is_read=False,
            read_at=None,
            link=link,
            created_at=now,
        )

    # ------------------------------------------------------------------ 创建意向
    async def create_from_match(self, principal: Any, match_id: int, payload: IntentionCreateRequest) -> dict[str, Any]:
        buyer = await self._buyer(principal)
        self._validate_creation_payload(payload)
        match = await self._store.get_match(match_id)
        if match is None:
            raise ApiError(404, 40401, "资源不存在")
        if match.buyer_id != buyer.id:
            raise ApiError(403, 40303, "不是资源所有者或参与者")
        work = await self._store.get_work(match.work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        if work.status == "archived" or match.status == "rejected":
            raise ApiError(409, 40903, "作品已下架或匹配已失效")
        return await self._create(
            buyer=buyer,
            work=work,
            match_id=match.id,
            payload=payload,
        )

    async def create_from_work(self, principal: Any, work_id: int, payload: IntentionCreateRequest) -> dict[str, Any]:
        buyer = await self._buyer(principal)
        self._validate_creation_payload(payload)
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        if work.inheritor_user_id == principal.user.id:
            raise ApiError(403, 40303, "不能对本人作品提交对接意向")
        if not is_public_work(work.status, work.review_status):
            raise ApiError(409, 40903, "作品已下架或暂不可见")
        return await self._create(buyer=buyer, work=work, match_id=None, payload=payload)

    async def _create(
        self,
        *,
        buyer: BuyerProfileInfo,
        work: WorkRecord,
        match_id: int | None,
        payload: IntentionCreateRequest,
    ) -> dict[str, Any]:
        inheritor_profile = await self._store.get_inheritor_profile(work.inheritor_user_id)
        if inheritor_profile is None:
            raise ApiError(409, 40903, "作品归属信息异常")
        now = self._clock()
        notification = self._new_notification(
            user_id=inheritor_profile.user_id,
            title="收到新的对接意向",
            content=f"作品《{work.title}》收到新的对接意向，请及时查看处理。",
            notification_type="match",
            link="/interests",
            now=now,
        )
        record = IntentionRecord(
            id=0,
            work_id=work.id,
            buyer_id=buyer.id,
            inheritor_id=work.inheritor_id,
            match_id=match_id,
            custom_request_id=None,
            message=payload.message,
            contact_method=payload.contact_method,
            contact_value=payload.contact_value,
            quantity=payload.quantity,
            intended_price=payload.intended_price,
            expected_delivery_at=payload.expected_delivery_at,
            status="pending",
            reject_reason=None,
            result=None,
            closed_at=None,
            created_at=now,
            updated_at=now,
        )
        saved = await self._store.create_intention(record, notification=notification, now=now)
        return await self._serialize(saved, include_replies=False)

    # ------------------------------------------------------------------ 查询
    async def list_received(
        self,
        principal: Any,
        *,
        status: str | None = None,
        work_id: int | None = None,
        sort: str = "created_at_desc",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        profile = await self._inheritor(principal)
        self._validate_list_filters(status=status, sort=sort)
        if work_id is not None:
            work = await self._store.get_work(work_id)
            if work is None or work.deleted_at is not None:
                raise ApiError(404, 40401, "资源不存在")
            require_owner(principal, work.inheritor_user_id)
        items, total = await self._store.list_intentions(
            {
                "scope": "received",
                "profile_id": profile.id,
                "status": status,
                "work_id": work_id,
                "sort": sort,
                "page": page,
                "page_size": page_size,
            }
        )
        work_cache: dict[int, tuple[WorkRecord, list[WorkImageRecord]] | None] = {}
        serialized = [await self._serialize(item, include_replies=False, work_cache=work_cache) for item in items]
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {
            "items": serialized,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        }

    async def list_sent(
        self,
        principal: Any,
        *,
        status: str | None = None,
        work_id: int | None = None,
        sort: str = "created_at_desc",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        profile = await self._buyer(principal)
        self._validate_list_filters(status=status, sort=sort)
        if work_id is not None:
            work = await self._store.get_work(work_id)
            if work is None or work.deleted_at is not None:
                raise ApiError(404, 40401, "资源不存在")
        items, total = await self._store.list_intentions(
            {
                "scope": "sent",
                "profile_id": profile.id,
                "status": status,
                "work_id": work_id,
                "sort": sort,
                "page": page,
                "page_size": page_size,
            }
        )
        work_cache: dict[int, tuple[WorkRecord, list[WorkImageRecord]] | None] = {}
        serialized = [await self._serialize(item, include_replies=False, work_cache=work_cache) for item in items]
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {
            "items": serialized,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        }

    async def get_detail(self, principal: Any, intention_id: int) -> dict[str, Any]:
        record = await self._store.get_intention(intention_id)
        if record is None:
            raise ApiError(404, 40401, "资源不存在")
        is_admin = principal.user.role == "admin"
        is_participant = principal.user.id in {record.buyer_user_id, record.inheritor_user_id}
        if not (is_admin or is_participant):
            raise ApiError(403, 40303, "不是资源所有者或参与者")
        return await self._serialize(record, include_replies=True)

    @staticmethod
    def _validate_list_filters(*, status: str | None, sort: str) -> None:
        if status is not None and status not in INTENTION_STATUSES:
            raise ApiError(400, 40001, "意向状态不合法")
        if sort not in INTENTION_SORTS:
            raise ApiError(400, 40001, "排序参数不合法")

    @staticmethod
    def _load_authorized(record: IntentionView | None, principal: Any) -> IntentionView:
        if record is None:
            raise ApiError(404, 40401, "资源不存在")
        if principal.user.role == "admin" or principal.user.id in {
            record.buyer_user_id,
            record.inheritor_user_id,
        }:
            return record
        raise ApiError(403, 40303, "不是资源所有者或参与者")

    # ------------------------------------------------------------------ 回复与状态
    async def add_reply(
        self, principal: Any, intention_id: int, payload: IntentionReplyCreateRequest
    ) -> dict[str, Any]:
        record = self._load_authorized(await self._store.get_intention(intention_id), principal)
        if record.status in {"rejected", "closed"}:
            raise ApiError(409, 40903, "已拒绝或关闭的意向不可回复")
        if principal.user.id == record.inheritor_user_id:
            sender_role = "inheritor"
            recipient_user_id = record.buyer_user_id
        elif principal.user.id == record.buyer_user_id:
            sender_role = "buyer"
            recipient_user_id = record.inheritor_user_id
        else:
            raise ApiError(403, 40303, "不是资源所有者或参与者")
        now = self._clock()
        notification = self._new_notification(
            user_id=recipient_user_id,
            title="收到新的对接回复",
            content=payload.message[:100],
            notification_type="message",
            link="/interests",
            now=now,
        )
        reply = await self._store.add_reply(
            intention_id=record.id,
            sender_id=principal.user.id,
            sender_role=sender_role,
            message=payload.message,
            notification=notification,
            now=now,
        )
        return serialize_reply(reply)

    async def update_status(
        self, principal: Any, intention_id: int, payload: IntentionStatusUpdateRequest
    ) -> dict[str, Any]:
        record = await self._store.get_intention(intention_id)
        if record is None:
            raise ApiError(404, 40401, "资源不存在")
        is_admin = principal.user.role == "admin"
        if not is_admin:
            if principal.user.role != "inheritor" or principal.user.id != record.inheritor_user_id:
                if principal.user.role not in {"inheritor"}:
                    raise ApiError(403, 40301, "当前角色无权执行该操作")
                raise ApiError(403, 40303, "不是资源所有者或参与者")
        if record.status != payload.expected_status:
            raise ApiError(409, 40903, "意向状态已变化，请刷新后重试")
        allowed = (payload.expected_status == "pending" and payload.status in {"accepted", "rejected"}) or (
            payload.expected_status == "accepted" and payload.status == "closed"
        )
        if not allowed:
            raise ApiError(409, 40903, "当前状态不允许该流转")
        now = self._clock()
        closed_at = now if payload.status == "closed" else None
        label = {"accepted": "已接受", "rejected": "已拒绝", "closed": "已关闭"}[payload.status]
        notification = self._new_notification(
            user_id=record.buyer_user_id,
            title=f"对接意向{label}",
            content=payload.result if payload.status == "closed" and payload.result else f"您提交的对接意向{label}。",
            notification_type="match",
            link="/interests",
            now=now,
        )
        updated = await self._store.update_status(
            intention_id=record.id,
            expected_status=payload.expected_status,
            new_status=payload.status,
            reject_reason=payload.reason if payload.status == "rejected" else None,
            result=payload.result if payload.status == "closed" else None,
            closed_at=closed_at,
            notification=notification,
            now=now,
        )
        return await self._serialize(updated, include_replies=True)
