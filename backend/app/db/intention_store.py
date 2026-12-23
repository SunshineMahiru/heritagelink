"""对接意向、回复与关联通知的 PostgreSQL 数据访问（P3-29，接口规范 6.3~6.9）。

- 每条意向查询统一关联买家/传承人档案与账号公开资料，归属判断只依据数据库记录；
- 创建意向、新增回复与状态变更与通知写入在同一事务内完成；
- 作品/买家唯一索引冲突映射为 40902，状态条件更新未命中映射为 40903。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.errors import ApiError
from app.db.session import Database
from app.db.works_store import SqlAlchemyWorksStore
from app.schemas.notification import NotificationRecord
from app.services.intentions import (
    INTENTION_SORTS,
    BuyerProfileInfo,
    InheritorProfileInfo,
    IntentionRecord,
    IntentionReplyRecord,
    IntentionView,
    MatchInfo,
)
from app.services.works import WorkImageRecord, WorkRecord

_VIEW_FROM = """
FROM connection_intentions ci
JOIN buyer_profiles bp ON bp.id = ci.buyer_id
JOIN users bu ON bu.id = bp.user_id
JOIN inheritor_profiles ip ON ip.id = ci.inheritor_id
JOIN users iu ON iu.id = ip.user_id
"""
_VIEW_SELECT = f"""
SELECT ci.id, ci.work_id, ci.buyer_id, ci.inheritor_id, ci.match_id, ci.custom_request_id,
       ci.message, ci.contact_method, ci.contact_value, ci.quantity, ci.intended_price,
       ci.expected_delivery_at, ci.status, ci.reject_reason, ci.result, ci.closed_at,
       ci.created_at, ci.updated_at,
       bp.user_id AS buyer_user_id,
       COALESCE(bp.company_name, bu.username) AS buyer_display_name,
       bp.buyer_type AS buyer_type,
       bp.company_name AS buyer_company_name,
       bp.interested_crafts AS buyer_interested_crafts,
       bp.bio AS buyer_bio,
       ip.user_id AS inheritor_user_id,
       ip.real_name AS inheritor_display_name,
       ip.region AS inheritor_region,
       ip.craft_types AS inheritor_craft_types,
       ip.is_certified AS inheritor_is_certified,
       iu.avatar_url AS inheritor_avatar_url
{_VIEW_FROM}
"""
_COLUMNS = (
    "id, work_id, buyer_id, inheritor_id, match_id, custom_request_id, message, contact_method, "
    "contact_value, quantity, intended_price, expected_delivery_at, status, reject_reason, result, "
    "closed_at, created_at, updated_at"
)
_REPLY_COLUMNS = "id, intention_id, sender_id, sender_role, message, created_at"


def _view_from_row(row: Mapping[str, Any]) -> IntentionView:
    data = dict(row)
    data["buyer_interested_crafts"] = list(data.get("buyer_interested_crafts") or [])
    data["inheritor_craft_types"] = list(data.get("inheritor_craft_types") or [])
    return IntentionView(**data)


def _reply_from_row(row: Mapping[str, Any]) -> IntentionReplyRecord:
    return IntentionReplyRecord(**dict(row))


async def _insert_notification(session: Any, notification: NotificationRecord) -> None:
    if notification is None:
        return
    await session.execute(
        text(
            "INSERT INTO notifications (user_id, title, content, type, is_read, link, created_at) "
            "VALUES (:user_id, :title, :content, :type, FALSE, :link, :created_at)"
        ),
        {
            "user_id": notification.user_id,
            "title": notification.title,
            "content": notification.content,
            "type": notification.type,
            "link": notification.link,
            "created_at": notification.created_at,
        },
    )


class SqlAlchemyIntentionStore:
    def __init__(self, database: Database) -> None:
        self._database = database
        self._works = SqlAlchemyWorksStore(database)

    # ------------------------------------------------------------------ 档案与作品
    async def get_buyer_profile(self, user_id: int) -> BuyerProfileInfo | None:
        query = text(
            "SELECT bp.id, bp.user_id, COALESCE(bp.company_name, u.username) AS display_name, "
            "bp.buyer_type, bp.company_name, bp.interested_crafts, bp.bio "
            "FROM buyer_profiles bp JOIN users u ON u.id = bp.user_id WHERE bp.user_id = :user_id"
        )
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        if row is None:
            return None
        data = dict(row)
        data["interested_crafts"] = list(data.get("interested_crafts") or [])
        return BuyerProfileInfo(**data)

    async def get_inheritor_profile(self, user_id: int) -> InheritorProfileInfo | None:
        query = text(
            "SELECT ip.id, ip.user_id, ip.real_name AS display_name, u.avatar_url, ip.region, "
            "ip.craft_types, ip.is_certified "
            "FROM inheritor_profiles ip JOIN users u ON u.id = ip.user_id WHERE ip.user_id = :user_id"
        )
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        if row is None:
            return None
        data = dict(row)
        data["craft_types"] = list(data.get("craft_types") or [])
        return InheritorProfileInfo(**data)

    async def get_match(self, match_id: int) -> MatchInfo | None:
        query = text("SELECT id, work_id, buyer_id, status FROM market_matches WHERE id = :match_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"match_id": match_id})).mappings().one_or_none()
        return MatchInfo(**dict(row)) if row else None

    async def get_work(self, work_id: int) -> WorkRecord | None:
        return await self._works.get_work(work_id)

    async def images_for_work(self, work_id: int) -> list[WorkImageRecord]:
        return await self._works.images_for_work(work_id)

    async def _fetch_view(self, session: Any, intention_id: int) -> IntentionView:
        row = (
            (await session.execute(text(f"{_VIEW_SELECT} WHERE ci.id = :intention_id"), {"intention_id": intention_id}))
            .mappings()
            .one()
        )
        return _view_from_row(row)

    # ------------------------------------------------------------------ 创建与查询
    async def create_intention(
        self, record: IntentionRecord, *, notification: NotificationRecord | None, now: datetime
    ) -> IntentionView:
        query = text(
            "INSERT INTO connection_intentions "
            "(work_id, buyer_id, inheritor_id, match_id, custom_request_id, message, contact_method, "
            "contact_value, quantity, intended_price, expected_delivery_at, status, created_at, updated_at) "
            "VALUES (:work_id, :buyer_id, :inheritor_id, :match_id, :custom_request_id, :message, "
            ":contact_method, :contact_value, :quantity, :intended_price, :expected_delivery_at, 'pending', "
            ":now, :now) RETURNING id"
        )
        try:
            async with self._database.session_factory() as session:
                intention_id = int(
                    (
                        await session.execute(
                            query,
                            {
                                "work_id": record.work_id,
                                "buyer_id": record.buyer_id,
                                "inheritor_id": record.inheritor_id,
                                "match_id": record.match_id,
                                "custom_request_id": record.custom_request_id,
                                "message": record.message,
                                "contact_method": record.contact_method,
                                "contact_value": record.contact_value,
                                "quantity": record.quantity,
                                "intended_price": record.intended_price,
                                "expected_delivery_at": record.expected_delivery_at,
                                "now": now,
                            },
                        )
                    ).scalar_one()
                )
                await _insert_notification(session, notification)
                view = await self._fetch_view(session, intention_id)
                await session.commit()
                return view
        except IntegrityError as exc:
            sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
            if sqlstate == "23505":
                raise ApiError(409, 40902, "您已对该作品提交过对接意向") from exc
            raise

    async def get_intention(self, intention_id: int) -> IntentionView | None:
        query = text(f"{_VIEW_SELECT} WHERE ci.id = :intention_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"intention_id": intention_id})).mappings().one_or_none()
        return _view_from_row(row) if row else None

    async def list_intentions(self, query: dict[str, Any]) -> tuple[list[IntentionView], int]:
        where: list[str] = []
        params: dict[str, Any] = {
            "limit": query["page_size"],
            "offset": (query["page"] - 1) * query["page_size"],
        }
        if query.get("scope") == "received":
            where.append("ci.inheritor_id = :profile_id")
            params["profile_id"] = query["profile_id"]
        else:
            where.append("ci.buyer_id = :profile_id")
            params["profile_id"] = query["profile_id"]
        if query.get("status"):
            where.append("ci.status = :status")
            params["status"] = query["status"]
        if query.get("work_id") is not None:
            where.append("ci.work_id = :work_id")
            params["work_id"] = query["work_id"]
        clause = " AND ".join(where)
        sort_sql = INTENTION_SORTS.get(query.get("sort", "created_at_desc"), INTENTION_SORTS["created_at_desc"])
        count_query = text(f"SELECT COUNT(*) {_VIEW_FROM} WHERE {clause}")
        data_query = text(f"{_VIEW_SELECT} WHERE {clause} ORDER BY {sort_sql} LIMIT :limit OFFSET :offset")
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_view_from_row(row) for row in rows], total

    async def list_replies(self, intention_id: int) -> list[IntentionReplyRecord]:
        query = text(
            f"SELECT {_REPLY_COLUMNS} FROM intention_replies WHERE intention_id = :intention_id "
            "ORDER BY created_at ASC, id ASC"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, {"intention_id": intention_id})).mappings().all()
        return [_reply_from_row(row) for row in rows]

    async def add_reply(
        self,
        *,
        intention_id: int,
        sender_id: int,
        sender_role: str,
        message: str,
        notification: NotificationRecord | None,
        now: datetime,
    ) -> IntentionReplyRecord:
        query = text(
            "INSERT INTO intention_replies (intention_id, sender_id, sender_role, message, created_at) "
            f"VALUES (:intention_id, :sender_id, :sender_role, :message, :now) RETURNING {_REPLY_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "intention_id": intention_id,
                            "sender_id": sender_id,
                            "sender_role": sender_role,
                            "message": message,
                            "now": now,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await _insert_notification(session, notification)
            await session.commit()
        return _reply_from_row(row)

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
    ) -> IntentionView:
        update = text(
            "UPDATE connection_intentions SET status = :new_status, reject_reason = :reject_reason, "
            "result = :result, closed_at = :closed_at, updated_at = :now "
            "WHERE id = :intention_id AND status = :expected_status RETURNING id"
        )
        async with self._database.session_factory() as session:
            updated = (
                await session.execute(
                    update,
                    {
                        "new_status": new_status,
                        "reject_reason": reject_reason,
                        "result": result,
                        "closed_at": closed_at,
                        "now": now,
                        "intention_id": intention_id,
                        "expected_status": expected_status,
                    },
                )
            ).scalar_one_or_none()
            if updated is None:
                await session.rollback()
                raise ApiError(409, 40903, "意向状态已变化，请刷新后重试")
            await _insert_notification(session, notification)
            view = await self._fetch_view(session, intention_id)
            await session.commit()
        return view
