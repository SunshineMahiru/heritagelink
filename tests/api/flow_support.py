"""业务流程接口测试公共夹具（P4-03：发布、意向、通知、智能体与分析任务）。

在仓库根目录执行：``pytest tests/api``。

- 复用 ``tests/api/api_support.py`` 的 ``ApiEnv`` 完成真实注册/登录与令牌签发；
- 发布、意向与通知使用与 SQL Store 语义一致的内存实现，经路由依赖覆盖注入；
- 智能体会话与分析任务接口使用可记录调用参数的服务替身，校验路由层鉴权、幂等与参数校验；
- 每个 ``FlowEnv`` 独立创建应用与内存数据，用例之间不共享状态。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from api_support import ApiEnv, auth_header

from app.api.agent import get_agent_service
from app.api.analysis import get_analysis_service
from app.api.intentions import get_intention_service
from app.api.notifications import get_notification_service
from app.api.publish import get_publish_service
from app.core.errors import ApiError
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
from app.services.publish import CopyDraftRecord, PublishRecordData, PublishService
from app.services.works import WorkRecord

FLOW_NOW = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
DRAFT_PAYLOAD: dict[str, Any] = {
    "work_id": 101,
    "content_type": "ecommerce",
    "title": "青花缠枝莲纹梅瓶",
    "content": "景德镇手工绘制青花缠枝莲纹，适合陈设与收藏。",
    "tone": "plain",
}
INTENTION_PAYLOAD: dict[str, Any] = {
    "message": "希望采购用于品牌联名开发",
    "contact_method": "phone",
    "contact_value": "13800138000",
    "quantity": 2,
    "intended_price": "2680.00",
    "expected_delivery_at": "2026-12-30",
}


def _flow_publish_work(
    work_id: int, owner_user_id: int, *, status: str = "matched"
) -> WorkRecord:
    return WorkRecord(
        id=work_id,
        inheritor_id=owner_user_id * 100,
        inheritor_user_id=owner_user_id,
        title="青花缠枝莲纹梅瓶" if status == "matched" else "粉彩花鸟瓶",
        craft_type="ceramic",
        sub_type="blue_and_white",
        status=status,
        display_name=f"传承人{owner_user_id}",
        is_certified=True,
    )


# ---------------------------------------------------------------------------
# 发布内存 Store（与 backend/tests/test_publish.py 语义一致）
# ---------------------------------------------------------------------------
class InMemoryPublishStore:
    def __init__(self) -> None:
        self.profiles: dict[int, tuple[int, bool]] = {1: (100, True), 2: (200, True)}
        self.works: dict[int, WorkRecord] = {
            101: _flow_publish_work(101, 1, status="matched"),
            102: _flow_publish_work(102, 1, status="analyzed"),
            103: _flow_publish_work(103, 2, status="matched"),
        }
        self.drafts: dict[int, CopyDraftRecord] = {}
        self.records: dict[int, PublishRecordData] = {}
        self._draft_id = 1
        self._record_id = 1

    async def get_inheritor_profile(self, user_id: int):
        return self.profiles.get(user_id)

    async def get_work(self, work_id: int):
        return self.works.get(work_id)

    async def create_draft(self, record: CopyDraftRecord, *, now: datetime):
        saved = replace(record, id=self._draft_id, created_at=now, updated_at=now)
        self._draft_id += 1
        self.drafts[saved.id] = saved
        return saved

    async def get_draft(self, draft_id: int):
        return self.drafts.get(draft_id)

    async def update_draft(
        self, *, draft_id: int, expected_version: int, changes: dict, now: datetime
    ):
        draft = self.drafts.get(draft_id)
        if draft is None:
            raise ApiError(404, 40401, "草稿不存在")
        if draft.version != expected_version:
            raise ApiError(409, 40903, "草稿状态或版本冲突")
        updated = replace(draft, **changes, version=draft.version + 1, updated_at=now)
        self.drafts[draft_id] = updated
        return updated

    async def list_drafts(self, query: dict):
        items = []
        for draft in self.drafts.values():
            work = self.works[draft.work_id]
            if (
                query.get("owner_user_id") is not None
                and work.inheritor_user_id != query["owner_user_id"]
            ):
                continue
            if query.get("work_id") is not None and draft.work_id != query["work_id"]:
                continue
            if (
                query.get("content_type")
                and draft.content_type != query["content_type"]
            ):
                continue
            if query.get("status") and draft.status != query["status"]:
                continue
            items.append(draft)
        if query["sort"] == "updated_at_desc":
            items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        else:
            items.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        total = len(items)
        start = (query["page"] - 1) * query["page_size"]
        return items[start : start + query["page_size"]], total

    async def confirm_publish(
        self,
        *,
        draft_id: int,
        expected_draft_version: int,
        draft_changes: dict,
        record: PublishRecordData,
        work_update: dict | None,
        now: datetime,
    ):
        draft = self.drafts.get(draft_id)
        if draft is None:
            raise ApiError(404, 40401, "草稿不存在")
        if draft.version != expected_draft_version:
            raise ApiError(409, 40903, "草稿内容已变化")
        if work_update is not None:
            work = self.works[record.work_id]
            if work.status != work_update["expected_status"]:
                raise ApiError(409, 40903, "作品当前状态不允许发布")
            self.works[record.work_id] = replace(
                work,
                status=work_update["new_status"],
                review_status=work_update["review_status"],
                published_at=work_update["published_at"],
                version=work.version + 1,
            )
        updated_draft = replace(
            draft, **draft_changes, version=draft.version + 1, updated_at=now
        )
        self.drafts[draft_id] = updated_draft
        saved_record = replace(
            record, id=self._record_id, created_at=now, updated_at=now
        )
        self._record_id += 1
        self.records[saved_record.id] = saved_record
        return updated_draft, saved_record

    async def list_publish_records(self, query: dict):
        items = []
        for record in self.records.values():
            work = self.works[record.work_id]
            if (
                query.get("owner_user_id") is not None
                and work.inheritor_user_id != query["owner_user_id"]
            ):
                continue
            if query.get("work_id") is not None and record.work_id != query["work_id"]:
                continue
            if query.get("platform") and record.platform != query["platform"]:
                continue
            if query.get("status") and record.status != query["status"]:
                continue
            items.append(record)
        items.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        total = len(items)
        start = (query["page"] - 1) * query["page_size"]
        return items[start : start + query["page_size"]], total


class RecordingCopyStarter:
    """记录文案生成会话启动参数，不连接真实数据库或模型。"""

    def __init__(self) -> None:
        self.calls: list[tuple[int, int, list[str], str | None]] = []

    async def start_copywriting_session(
        self, principal, *, work_id: int, versions: list[str], instructions
    ):
        self.calls.append((principal.user.id, work_id, list(versions), instructions))
        return {"session_id": 88, "status": "active", "phase": "copywriting"}


# ---------------------------------------------------------------------------
# 意向与通知内存 Store（与 backend/tests/test_intentions.py 语义一致）
# ---------------------------------------------------------------------------
class InMemoryIntentionStore:
    """同时实现意向查询与通知查询接口的内存实现。"""

    def __init__(self) -> None:
        self.buyers: dict[int, BuyerProfileInfo] = {
            3: BuyerProfileInfo(
                id=1,
                user_id=3,
                display_name="青瓷研究所",
                buyer_type="brand",
                company_name="青瓷研究所",
                interested_crafts=["ceramic"],
                bio="关注青花瓷",
            ),
            4: BuyerProfileInfo(
                id=2, user_id=4, display_name="收藏家乙", buyer_type="collector"
            ),
        }
        self.inheritors: dict[int, InheritorProfileInfo] = {
            1: InheritorProfileInfo(
                id=11,
                user_id=1,
                display_name="传承人1",
                region="江西景德镇",
                craft_types=["ceramic"],
                is_certified=True,
            ),
            2: InheritorProfileInfo(
                id=12, user_id=2, display_name="传承人2", is_certified=True
            ),
        }
        self.works: dict[int, WorkRecord] = {
            201: WorkRecord(
                id=201,
                inheritor_id=11,
                inheritor_user_id=1,
                title="青花缠枝莲纹梅瓶",
                craft_type="ceramic",
                sub_type="blue_and_white",
                status="published",
                review_status="not_required",
                display_name="传承人1",
                is_certified=True,
            ),
            202: WorkRecord(
                id=202,
                inheritor_id=11,
                inheritor_user_id=1,
                title="未发布草稿",
                craft_type="ceramic",
                sub_type="blue_and_white",
                status="draft",
                display_name="传承人1",
                is_certified=True,
            ),
            203: WorkRecord(
                id=203,
                inheritor_id=12,
                inheritor_user_id=2,
                title="苏绣团扇",
                craft_type="embroidery",
                sub_type="su_xiu",
                status="published",
                review_status="not_required",
                display_name="传承人2",
                is_certified=True,
            ),
        }
        self.matches: dict[int, MatchInfo] = {
            7: MatchInfo(id=7, work_id=201, buyer_id=1, status="pending"),
            8: MatchInfo(id=8, work_id=201, buyer_id=2, status="pending"),
            9: MatchInfo(id=9, work_id=202, buyer_id=1, status="rejected"),
        }
        self.intentions: dict[int, IntentionView] = {}
        self.replies: dict[int, list[IntentionReplyRecord]] = {}
        self.notifications: dict[int, NotificationRecord] = {}
        self._intention_id = 1
        self._reply_id = 1
        self._notification_id = 1

    def _insert_notification(
        self, notification: NotificationRecord | None, now: datetime
    ) -> None:
        if notification is None:
            return
        stored = replace(notification, id=self._notification_id, created_at=now)
        self.notifications[stored.id] = stored
        self._notification_id += 1

    def _view(self, record: IntentionRecord) -> IntentionView:
        buyer = next(
            item for item in self.buyers.values() if item.id == record.buyer_id
        )
        inheritor = next(
            item for item in self.inheritors.values() if item.id == record.inheritor_id
        )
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
            if (
                existing.work_id == record.work_id
                and existing.buyer_id == record.buyer_id
            ):
                raise ApiError(409, 40902, "您已对该作品提交过对接意向")
        stored = replace(
            self._view(record), id=self._intention_id, created_at=now, updated_at=now
        )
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

    async def add_reply(
        self, *, intention_id, sender_id, sender_role, message, notification, now
    ):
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
        items = [
            item for item in self.notifications.values() if item.user_id == user_id
        ]
        if is_read is not None:
            items = [item for item in items if item.is_read is is_read]
        if type is not None:
            items = [item for item in items if item.type == type]
        items.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        total = len(items)
        start = (page - 1) * page_size
        return items[start : start + page_size], total

    async def count_unread(self, user_id: int):
        return sum(
            1
            for item in self.notifications.values()
            if item.user_id == user_id and not item.is_read
        )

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


# ---------------------------------------------------------------------------
# 智能体会话与分析任务服务替身
# ---------------------------------------------------------------------------
def _session_payload(session_id: int = 11) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "session_type": "analysis",
        "work_id": 201,
        "status": "active",
        "phase": "queued",
        "resumable_phase": None,
        "current_step": "排队中",
        "progress": 0.0,
        "last_message_preview": None,
        "total_tokens": 0,
        "total_latency": 0.0,
        "created_at": "2026-12-24T10:00:00Z",
        "updated_at": "2026-12-24T10:00:00Z",
    }


def _analysis_task_payload(task_id: int = 5) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "work_id": 201,
        "session_id": 1,
        "status": "queued",
        "phase": "queued",
        "progress": 0.0,
        "current_step": "排队中",
        "result_work_id": None,
        "error": None,
        "created_at": "2026-12-24T10:00:00Z",
        "started_at": None,
        "finished_at": None,
    }


class RecordingAgentService:
    """记录路由层传入的 principal 与请求参数，并按角色返回契约响应。"""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def create_session(self, principal, payload):
        if principal.user.role != "inheritor":
            raise ApiError(403, 40301, "仅认证传承人可使用智能体会话")
        self.calls.append(
            (
                "create",
                principal.user.id,
                payload.session_type,
                payload.work_id,
                payload.message,
            )
        )
        return _session_payload(11)

    async def list_sessions(self, principal, **kwargs):
        self.calls.append(("list", principal.user.id, kwargs))
        return {
            "items": [_session_payload(11)],
            "total": 1,
            "page": 1,
            "page_size": 20,
            "total_pages": 1,
        }

    async def get_session(self, principal, session_id: int):
        self.calls.append(("get", principal.user.id, session_id))
        return _session_payload(session_id)

    async def update_session_title(self, principal, session_id: int, title: str):
        self.calls.append(("update_title", principal.user.id, session_id, title))
        if session_id != 11:
            raise ApiError(404, 40401, "资源不存在")
        if principal.user.id != 1:
            raise ApiError(403, 40303, "不是资源所有者或参与者")
        return {**_session_payload(session_id), "title": title}

    async def send_message(self, principal, session_id: int, payload):
        if principal.user.role != "inheritor":
            raise ApiError(403, 40301, "仅认证传承人可发送会话消息")
        self.calls.append(
            (
                "message",
                principal.user.id,
                session_id,
                payload.message,
                payload.expected_phase,
            )
        )
        return {
            "message": {
                "message_id": 1,
                "session_id": session_id,
                "sender": "user",
                "content": payload.message,
                "content_type": "text",
                "sequence": 1,
                "created_at": "2026-12-24T10:00:00Z",
            },
            "session": {**_session_payload(session_id), "phase": "searching"},
        }

    async def list_messages(self, principal, session_id: int, **kwargs):
        self.calls.append(("messages", principal.user.id, session_id, kwargs))
        return {"items": [], "total": 0, "page": 1, "page_size": 20, "total_pages": 0}

    async def list_tool_calls(self, principal, session_id: int, **kwargs):
        self.calls.append(("tool_calls", principal.user.id, session_id, kwargs))
        return {"items": [], "total": 0, "page": 1, "page_size": 20, "total_pages": 0}

    async def confirm(self, principal, session_id: int, payload):
        if principal.user.role != "inheritor":
            raise ApiError(403, 40301, "仅认证传承人可确认")
        self.calls.append(("confirm", principal.user.id, session_id, payload.action))
        return {
            "confirmation_id": 3,
            "confirmed_by": principal.user.id,
            "confirmed_at": "2026-12-24T10:00:00Z",
            "action": payload.action,
            "needs_copywriting": payload.needs_copywriting,
            "session": {**_session_payload(session_id), "phase": "reviewing"},
        }

    async def interrupt(self, principal, session_id: int):
        if principal.user.role != "inheritor":
            raise ApiError(403, 40301, "仅认证传承人可中断")
        self.calls.append(("interrupt", principal.user.id, session_id))
        return {**_session_payload(session_id), "status": "interrupted"}

    async def resume(self, principal, session_id: int):
        if principal.user.role != "inheritor":
            raise ApiError(403, 40301, "仅认证传承人可恢复")
        self.calls.append(("resume", principal.user.id, session_id))
        return {**_session_payload(session_id), "status": "active"}


class RecordingAnalysisService:
    """记录分析任务路由调用参数并返回契约响应。"""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def create_analysis_task(
        self, principal, work_id, payload, *, idempotency_key: str
    ):
        if principal.user.role != "inheritor":
            raise ApiError(403, 40301, "仅认证传承人可发起作品分析")
        self.calls.append(
            (
                "create",
                principal.user.id,
                work_id,
                idempotency_key,
                payload.expected_status,
                payload.knowledge_top_k,
            )
        )
        return _analysis_task_payload(5)

    async def get_analysis_task(self, principal, task_id: int):
        self.calls.append(("task", principal.user.id, task_id))
        return {
            **_analysis_task_payload(task_id),
            "status": "succeeded",
            "phase": "completed",
            "progress": 1.0,
            "current_step": "已完成",
            "result_work_id": 201,
            "started_at": "2026-12-24T10:00:01Z",
            "finished_at": "2026-12-24T10:00:05Z",
        }

    async def get_work_analysis(self, principal, work_id: int):
        self.calls.append(("analysis", principal.user.id, work_id))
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
            "created_at": "2026-12-24T10:00:05Z",
        }


# ---------------------------------------------------------------------------
# 统一流程环境
# ---------------------------------------------------------------------------
class FlowEnv(ApiEnv):
    """在 ApiEnv 基础上装配发布、意向、通知、智能体与分析任务服务。"""

    def __init__(self) -> None:
        super().__init__()
        self.inheritor_uid, self.inheritor_token = self.register_inheritor(1)
        self.other_inheritor_uid, self.other_inheritor_token = self.register_inheritor(
            2
        )
        self.buyer_uid, self.buyer_token = self.register_buyer(1)
        self.other_buyer_uid, self.other_buyer_token = self.register_buyer(2)

        self.publish_store = InMemoryPublishStore()
        self.publish_starter = RecordingCopyStarter()
        self.publish_service = PublishService(
            self.publish_store,
            app_base_url="http://localhost:8000",
            session_starter=self.publish_starter,
            clock=lambda: FLOW_NOW,
        )
        self.intention_store = InMemoryIntentionStore()
        self.intention_service = IntentionService(
            self.intention_store, clock=lambda: FLOW_NOW
        )
        self.notification_service = NotificationService(
            self.intention_store, clock=lambda: FLOW_NOW
        )
        self.agent_service = RecordingAgentService()
        self.analysis_service = RecordingAnalysisService()
        self.app.dependency_overrides[get_publish_service] = (
            lambda: self.publish_service
        )
        self.app.dependency_overrides[get_intention_service] = (
            lambda: self.intention_service
        )
        self.app.dependency_overrides[get_notification_service] = (
            lambda: self.notification_service
        )
        self.app.dependency_overrides[get_agent_service] = lambda: self.agent_service
        self.app.dependency_overrides[get_analysis_service] = (
            lambda: self.analysis_service
        )

    def headers(self, token: str, *, key: str | None = None) -> dict[str, str]:
        result = auth_header(token)
        if key is not None:
            result["Idempotency-Key"] = key
        return result

    def confirm_payload(
        self, draft: dict[str, Any], **overrides: Any
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "work_id": draft["work_id"],
            "draft_id": draft["draft_id"],
            "expected_draft_version": draft["version"],
            "platform": "heritage_link",
            "title": draft["title"],
            "content": draft["content"],
        }
        payload.update(overrides)
        return payload


def draft_request(**overrides: Any) -> dict[str, Any]:
    return {**DRAFT_PAYLOAD, **overrides}


def intention_request(**overrides: Any) -> dict[str, Any]:
    return {**INTENTION_PAYLOAD, **overrides}


def expected_price(value: str) -> Decimal:
    return Decimal(value)
