"""发布管理领域服务（P3-10，接口规范 7.2~7.9）。

- 文案草稿：手动保存、编辑、拒绝与查询；编辑与确认均使用乐观锁版本号；
- 生成文案：受理后由文案智能体会话异步执行，不返回孤立任务 ID；
- 确认发布：站内发布 P0 免审直接置为 ``published`` 并生成公开地址；外部手工只生成
  可复制文本与记录，不改变作品状态，也不声称外部发布成功；
- 确认时校验草稿当前版本、草稿归属与可发布状态，写最终内容 SHA-256 快照。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from app.core.errors import ApiError
from app.core.permissions import require_inheritor, require_owner
from app.schemas.publish import (
    CONTENT_TYPES,
    DRAFT_STATUSES,
    PLATFORMS,
    PUBLISH_STATUSES,
    DraftCreateRequest,
    DraftRejectRequest,
    DraftUpdateRequest,
    GenerateCopyRequest,
    PublishConfirmRequest,
)
from app.services.works import WorkRecord, format_time

DEFAULT_VERSIONS = ["ecommerce", "social", "exhibition"]
PUBLISH_RECORD_FIELDS = (
    "id",
    "work_id",
    "draft_id",
    "platform",
    "content_type",
    "title",
    "content",
    "content_version",
    "content_hash",
    "status",
    "review_status",
    "confirmed_by",
    "published_url",
    "external_action",
    "failure_reason",
    "published_at",
    "created_at",
    "updated_at",
)
DRAFT_OWNER_ONLY = frozenset({"generate_copy", "create_draft", "update_draft", "reject_draft", "confirm_publish"})


def content_hash(title: str, content: str) -> str:
    """确认快照哈希：最终标题与正文以换行连接后的 UTF-8 SHA-256。"""

    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


@dataclass
class CopyDraftRecord:
    id: int
    work_id: int
    session_id: int | None = None
    content_type: str = ""
    title: str = ""
    content: str = ""
    tone: str | None = None
    status: str = "draft"
    review_status: str = "not_required"
    source: str = "manual"
    version: int = 1
    word_count: int = 0
    content_hash: str | None = None
    reject_reason: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class PublishRecordData:
    id: int
    work_id: int
    draft_id: int | None
    platform: str
    content_type: str
    title: str
    content: str
    content_version: int
    content_hash: str | None
    status: str
    review_status: str
    confirmed_by: int | None
    published_url: str | None
    external_action: str | None
    failure_reason: str | None
    published_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


def serialize_draft(record: CopyDraftRecord) -> dict[str, Any]:
    return {
        "draft_id": record.id,
        "work_id": record.work_id,
        "content_type": record.content_type,
        "title": record.title,
        "content": record.content,
        "tone": record.tone,
        "status": record.status,
        "review_status": record.review_status,
        "source": record.source,
        "version": record.version,
        "word_count": record.word_count,
        "created_at": format_time(record.created_at),
        "updated_at": format_time(record.updated_at),
    }


def serialize_publish_record(record: PublishRecordData) -> dict[str, Any]:
    copy_text = f"{record.title}\n\n{record.content}" if record.platform == "external_manual" else None
    return {
        "publish_record_id": record.id,
        "work_id": record.work_id,
        "draft_id": record.draft_id,
        "platform": record.platform,
        "content_type": record.content_type,
        "title": record.title,
        "content": record.content,
        "status": record.status,
        "review_status": record.review_status,
        "confirmed_by": record.confirmed_by,
        "published_url": record.published_url,
        "copy_text": copy_text,
        "external_action": record.external_action,
        "failure_reason": record.failure_reason,
        "created_at": format_time(record.created_at),
        "published_at": format_time(record.published_at),
    }


class CopySessionStarter(Protocol):
    async def start_copywriting_session(
        self, principal: Any, *, work_id: int, versions: list[str], instructions: str | None
    ) -> dict[str, Any]: ...


class PublishStore(Protocol):
    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None: ...

    async def get_work(self, work_id: int) -> WorkRecord | None: ...

    async def create_draft(self, record: CopyDraftRecord, *, now: datetime) -> CopyDraftRecord: ...

    async def get_draft(self, draft_id: int) -> CopyDraftRecord | None: ...

    async def update_draft(
        self,
        *,
        draft_id: int,
        expected_version: int,
        changes: dict[str, Any],
        now: datetime,
    ) -> CopyDraftRecord: ...

    async def list_drafts(self, query: dict[str, Any]) -> tuple[list[CopyDraftRecord], int]: ...

    async def confirm_publish(
        self,
        *,
        draft_id: int,
        expected_draft_version: int,
        draft_changes: dict[str, Any],
        record: PublishRecordData,
        work_update: dict[str, Any] | None,
        now: datetime,
    ) -> tuple[CopyDraftRecord, PublishRecordData]: ...

    async def list_publish_records(self, query: dict[str, Any]) -> tuple[list[PublishRecordData], int]: ...


class PublishService:
    def __init__(
        self,
        store: PublishStore,
        *,
        app_base_url: str = "http://localhost:8000",
        session_starter: CopySessionStarter | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._app_base_url = app_base_url.rstrip("/")
        self._session_starter = session_starter
        self._clock = clock or (lambda: datetime.now(UTC))

    def bind_session_starter(self, starter: CopySessionStarter) -> None:
        """晚绑定文案会话执行器，避免发布服务与智能体服务循环依赖。"""

        self._session_starter = starter

    # ------------------------------------------------------------------ 权限与校验
    async def _require_certified_owner(self, principal: Any, work_id: int) -> WorkRecord:
        require_inheritor(principal)
        profile = await self._store.get_inheritor_profile(principal.user.id)
        if profile is None or not profile[1]:
            raise ApiError(403, 40302, "传承人认证状态不满足要求")
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        return work

    async def _load_draft_for_read(self, principal: Any, draft_id: int) -> tuple[CopyDraftRecord, WorkRecord]:
        draft = await self._store.get_draft(draft_id)
        if draft is None:
            raise ApiError(404, 40401, "资源不存在")
        work = await self._store.get_work(draft.work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        is_admin = principal.user.role == "admin"
        is_owner = principal.user.id == work.inheritor_user_id
        if not is_admin and not is_owner:
            raise ApiError(403, 40303, "不是资源所有者或参与者")
        return draft, work

    # ------------------------------------------------------------------ 生成文案
    async def generate_copy(self, principal: Any, payload: GenerateCopyRequest) -> dict[str, Any]:
        work = await self._require_certified_owner(principal, payload.work_id)
        if work.status != "matched":
            raise ApiError(409, 40903, "作品当前状态不允许生成文案")
        versions = list(payload.versions) if payload.versions is not None else list(DEFAULT_VERSIONS)
        if self._session_starter is None:
            raise ApiError(503, 50301, "智能体服务暂不可用")
        session = await self._session_starter.start_copywriting_session(
            principal, work_id=work.id, versions=versions, instructions=payload.instructions
        )
        return {
            "session_id": session["session_id"],
            "work_id": work.id,
            "status": session.get("status", "active"),
            "phase": session.get("phase", "copywriting"),
            "requested_versions": versions,
        }

    # ------------------------------------------------------------------ 草稿查询
    async def list_drafts(
        self,
        principal: Any,
        *,
        work_id: int | None = None,
        content_type: str | None = None,
        status: str | None = None,
        sort: str = "updated_at_desc",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        if principal.user.role == "admin":
            owner_user_id = None
        else:
            require_inheritor(principal)
            owner_user_id = principal.user.id
        if content_type is not None and content_type not in CONTENT_TYPES:
            raise ApiError(400, 40001, "文案类型不合法")
        if status is not None and status not in DRAFT_STATUSES:
            raise ApiError(400, 40001, "草稿状态不合法")
        if sort not in {"updated_at_desc", "created_at_desc"}:
            raise ApiError(400, 40001, "排序参数不合法")
        if work_id is not None:
            work = await self._store.get_work(work_id)
            if work is None or work.deleted_at is not None:
                raise ApiError(404, 40401, "资源不存在")
            if owner_user_id is not None and work.inheritor_user_id != owner_user_id:
                raise ApiError(403, 40303, "不是资源所有者或参与者")
        items, total = await self._store.list_drafts(
            {
                "work_id": work_id,
                "content_type": content_type,
                "status": status,
                "owner_user_id": owner_user_id,
                "sort": sort,
                "page": page,
                "page_size": page_size,
            }
        )
        return self._page([serialize_draft(item) for item in items], total, page, page_size)

    async def get_draft(self, principal: Any, draft_id: int) -> dict[str, Any]:
        draft, _ = await self._load_draft_for_read(principal, draft_id)
        return serialize_draft(draft)

    # ------------------------------------------------------------------ 保存草稿
    async def create_draft(self, principal: Any, payload: DraftCreateRequest) -> dict[str, Any]:
        work = await self._require_certified_owner(principal, payload.work_id)
        if work.status not in {"matched", "published"}:
            raise ApiError(409, 40903, "作品当前状态不允许保存文案草稿")
        now = self._clock()
        record = await self._store.create_draft(
            CopyDraftRecord(
                id=0,
                work_id=work.id,
                content_type=payload.content_type,
                title=payload.title,
                content=payload.content,
                tone=payload.tone,
                status="draft",
                review_status="not_required",
                source="manual",
                version=1,
                word_count=len(payload.content),
                content_hash=content_hash(payload.title, payload.content),
                created_at=now,
                updated_at=now,
            ),
            now=now,
        )
        return serialize_draft(record)

    # ------------------------------------------------------------------ 编辑草稿
    async def update_draft(self, principal: Any, draft_id: int, payload: DraftUpdateRequest) -> dict[str, Any]:
        draft = await self._store.get_draft(draft_id)
        if draft is None:
            raise ApiError(404, 40401, "资源不存在")
        work = await self._store.get_work(draft.work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_inheritor(principal)
        require_owner(principal, work.inheritor_user_id)
        if draft.status in {"pending", "published"} or draft.review_status == "pending":
            raise ApiError(409, 40903, "审核中或已发布的草稿不可直接编辑")
        if draft.version != payload.version:
            raise ApiError(409, 40903, "草稿已被修改，请刷新后重试")
        fields = payload.model_fields_set
        title = payload.title if "title" in fields and payload.title is not None else draft.title
        content = payload.content if "content" in fields and payload.content is not None else draft.content
        tone = payload.tone if "tone" in fields else draft.tone
        changes: dict[str, Any] = {
            "title": title,
            "content": content,
            "tone": tone,
            "status": "draft",
            "review_status": "not_required",
            "reject_reason": None,
            "word_count": len(content),
            "content_hash": content_hash(title, content),
        }
        now = self._clock()
        updated = await self._store.update_draft(
            draft_id=draft_id, expected_version=payload.version, changes=changes, now=now
        )
        return serialize_draft(updated)

    # ------------------------------------------------------------------ 拒绝草稿
    async def reject_draft(self, principal: Any, draft_id: int, payload: DraftRejectRequest) -> dict[str, Any]:
        draft = await self._store.get_draft(draft_id)
        if draft is None:
            raise ApiError(404, 40401, "资源不存在")
        work = await self._store.get_work(draft.work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_inheritor(principal)
        require_owner(principal, work.inheritor_user_id)
        if draft.status not in {"draft", "rejected"} or draft.status != payload.expected_status:
            raise ApiError(409, 40903, "草稿当前状态不允许拒绝")
        updated = await self._store.update_draft(
            draft_id=draft_id,
            expected_version=draft.version,
            changes={"status": "rejected", "reject_reason": payload.reason},
            now=self._clock(),
        )
        return {
            "draft": serialize_draft(updated),
            "work_status": work.status,
            "publish_record_created": False,
        }

    # ------------------------------------------------------------------ 确认发布
    async def confirm_publish(self, principal: Any, payload: PublishConfirmRequest) -> dict[str, Any]:
        work = await self._require_certified_owner(principal, payload.work_id)
        draft = await self._store.get_draft(payload.draft_id)
        if draft is None:
            raise ApiError(404, 40401, "资源不存在")
        if draft.work_id != work.id:
            raise ApiError(409, 40903, "草稿不属于当前作品")
        if draft.status not in {"draft", "rejected", "approved"}:
            raise ApiError(409, 40903, "草稿当前状态不允许确认发布")
        if draft.version != payload.expected_draft_version:
            raise ApiError(409, 40903, "草稿内容已变化，旧确认失效，请重新确认")
        now = self._clock()
        digest = content_hash(payload.title, payload.content)
        if payload.platform == "heritage_link":
            if work.status != "matched":
                raise ApiError(409, 40903, "作品当前状态不允许发布")
            published_url = f"{self._app_base_url}/works/{work.id}"
            record_status = "published"
            draft_status = "published"
            published_at: datetime | None = now
            external_action = None
            work_update: dict[str, Any] | None = {
                "expected_status": "matched",
                "new_status": "published",
                "review_status": "not_required",
                "published_at": now,
            }
        else:
            if work.status not in {"matched", "published"}:
                raise ApiError(409, 40903, "作品当前状态不允许生成外部发布记录")
            published_url = None
            record_status = "approved"
            draft_status = "approved"
            published_at = None
            external_action = "manual_copy"
            work_update = None
        record_seed = PublishRecordData(
            id=0,
            work_id=work.id,
            draft_id=draft.id,
            platform=payload.platform,
            content_type=draft.content_type,
            title=payload.title,
            content=payload.content,
            content_version=draft.version + 1,
            content_hash=digest,
            status=record_status,
            review_status="not_required",
            confirmed_by=principal.user.id,
            published_url=published_url,
            external_action=external_action,
            failure_reason=None,
            published_at=published_at,
            created_at=now,
            updated_at=now,
        )
        updated_draft, record = await self._store.confirm_publish(
            draft_id=draft.id,
            expected_draft_version=payload.expected_draft_version,
            draft_changes={
                "title": payload.title,
                "content": payload.content,
                "status": draft_status,
                "review_status": "not_required",
                "reject_reason": None,
                "word_count": len(payload.content),
                "content_hash": digest,
            },
            record=record_seed,
            work_update=work_update,
            now=now,
        )
        del updated_draft
        return serialize_publish_record(record)

    # ------------------------------------------------------------------ 发布记录
    async def list_records(
        self,
        principal: Any,
        *,
        work_id: int | None = None,
        platform: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        if principal.user.role == "admin":
            owner_user_id = None
        else:
            require_inheritor(principal)
            owner_user_id = principal.user.id
        if platform is not None and platform not in PLATFORMS:
            raise ApiError(400, 40001, "发布平台不合法")
        if status is not None and status not in PUBLISH_STATUSES:
            raise ApiError(400, 40001, "发布状态不合法")
        if work_id is not None:
            work = await self._store.get_work(work_id)
            if work is None or work.deleted_at is not None:
                raise ApiError(404, 40401, "资源不存在")
            if owner_user_id is not None and work.inheritor_user_id != owner_user_id:
                raise ApiError(403, 40303, "不是资源所有者或参与者")
        items, total = await self._store.list_publish_records(
            {
                "work_id": work_id,
                "platform": platform,
                "status": status,
                "owner_user_id": owner_user_id,
                "page": page,
                "page_size": page_size,
            }
        )
        return self._page([serialize_publish_record(item) for item in items], total, page, page_size)

    @staticmethod
    def _page(items: list[dict[str, Any]], total: int, page: int, page_size: int) -> dict[str, Any]:
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {"items": items, "total": total, "page": page, "page_size": page_size, "total_pages": total_pages}
