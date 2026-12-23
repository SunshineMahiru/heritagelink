"""通知接口公共模型（P3-29，接口规范 8.1~8.2）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

NOTIFICATION_TYPES = ("system", "match", "publish", "message")


@dataclass
class NotificationRecord:
    id: int
    user_id: int
    title: str
    content: str | None
    type: str
    is_read: bool
    read_at: datetime | None
    link: str | None
    created_at: datetime | None


def serialize_notification(record: NotificationRecord) -> dict[str, Any]:
    from app.services.works import format_time

    return {
        "notification_id": record.id,
        "title": record.title,
        "content": record.content,
        "type": record.type,
        "is_read": bool(record.is_read),
        "link": record.link,
        "created_at": format_time(record.created_at),
        "read_at": format_time(record.read_at),
    }
