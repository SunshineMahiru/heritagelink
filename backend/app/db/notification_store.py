"""通知 PostgreSQL 数据访问（P3-29，接口规范 8.1~8.2）。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import text

from app.db.session import Database
from app.schemas.notification import NotificationRecord

_COLUMNS = "id, user_id, title, content, type, is_read, read_at, link, created_at"


def _record_from_row(row: Mapping[str, Any]) -> NotificationRecord:
    return NotificationRecord(**dict(row))


class SqlAlchemyNotificationStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def list_notifications(
        self, *, user_id: int, is_read: bool | None, type: str | None, page: int, page_size: int
    ) -> tuple[list[NotificationRecord], int]:
        where = ["user_id = :user_id"]
        params: dict[str, Any] = {"user_id": user_id, "limit": page_size, "offset": (page - 1) * page_size}
        if is_read is not None:
            where.append("is_read = :is_read")
            params["is_read"] = is_read
        if type is not None:
            where.append("type = :type")
            params["type"] = type
        clause = " AND ".join(where)
        count_query = text(f"SELECT COUNT(*) FROM notifications WHERE {clause}")
        data_query = text(
            f"SELECT {_COLUMNS} FROM notifications WHERE {clause} "
            "ORDER BY created_at DESC, id DESC LIMIT :limit OFFSET :offset"
        )
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_record_from_row(row) for row in rows], total

    async def count_unread(self, user_id: int) -> int:
        query = text("SELECT COUNT(*) FROM notifications WHERE user_id = :user_id AND is_read = FALSE")
        async with self._database.session_factory() as session:
            return int((await session.execute(query, {"user_id": user_id})).scalar_one())

    async def get_notification(self, notification_id: int) -> NotificationRecord | None:
        query = text(f"SELECT {_COLUMNS} FROM notifications WHERE id = :notification_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"notification_id": notification_id})).mappings().one_or_none()
        return _record_from_row(row) if row else None

    async def mark_read(self, notification_id: int, *, now: datetime) -> NotificationRecord | None:
        update = text(
            "UPDATE notifications SET is_read = TRUE, read_at = :now "
            f"WHERE id = :notification_id AND is_read = FALSE RETURNING {_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (
                (await session.execute(update, {"notification_id": notification_id, "now": now}))
                .mappings()
                .one_or_none()
            )
            await session.commit()
        if row is not None:
            return _record_from_row(row)
        return await self.get_notification(notification_id)
