"""通知查询与已读服务（P3-29，接口规范 8.1~8.2）。

- 只返回当前用户名下的通知；未读计数按用户全量统计，不受列表筛选影响；
- 重复标记已读幂等返回当前记录，不重复更新 ``read_at``。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from app.core.errors import ApiError
from app.schemas.notification import NOTIFICATION_TYPES, NotificationRecord, serialize_notification


class NotificationStore(Protocol):
    async def list_notifications(
        self, *, user_id: int, is_read: bool | None, type: str | None, page: int, page_size: int
    ) -> tuple[list[NotificationRecord], int]: ...

    async def count_unread(self, user_id: int) -> int: ...

    async def get_notification(self, notification_id: int) -> NotificationRecord | None: ...

    async def mark_read(self, notification_id: int, *, now: datetime) -> NotificationRecord | None: ...


def parse_bool_query(value: str | None) -> bool | None:
    """严格布尔查询参数：仅接受小写 ``true`` / ``false``。"""

    if value is None:
        return None
    if value == "true":
        return True
    if value == "false":
        return False
    raise ApiError(400, 40001, "参数校验失败", errors=[{"field": "query.is_read", "code": "bool_parsing"}])


class NotificationService:
    def __init__(self, store: NotificationStore, *, clock: Callable[[], datetime] | None = None) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))

    async def list_notifications(
        self,
        principal: Any,
        *,
        is_read: str | None = None,
        notification_type: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        read_filter = parse_bool_query(is_read)
        if notification_type is not None and notification_type not in NOTIFICATION_TYPES:
            raise ApiError(400, 40001, "通知类型不合法")
        items, total = await self._store.list_notifications(
            user_id=principal.user.id,
            is_read=read_filter,
            type=notification_type,
            page=page,
            page_size=page_size,
        )
        unread = await self._store.count_unread(principal.user.id)
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {
            "items": [serialize_notification(item) for item in items],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "unread_count": unread,
        }

    async def mark_read(self, principal: Any, notification_id: int) -> dict[str, Any]:
        record = await self._store.get_notification(notification_id)
        if record is None:
            raise ApiError(404, 40401, "资源不存在")
        if record.user_id != principal.user.id:
            raise ApiError(403, 40303, "不是资源所有者或参与者")
        if record.is_read:
            return serialize_notification(record)
        updated = await self._store.mark_read(notification_id, now=self._clock())
        if updated is None:
            raise ApiError(404, 40401, "资源不存在")
        return serialize_notification(updated)
