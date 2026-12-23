"""发布管理 PostgreSQL 数据访问（P3-10）。

草稿创建/更新、确认发布与作品状态变更在事务内完成；更新与确认均使用版本号条件写入，
并发冲突统一返回 40903。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import text

from app.core.errors import ApiError
from app.db.session import Database
from app.services.publish import CopyDraftRecord, PublishRecordData
from app.services.works import WorkRecord

_DRAFT_COLUMNS = (
    "id, work_id, session_id, content_type, title, content, tone, status, review_status, source, "
    "version, word_count, content_hash, reject_reason, created_at, updated_at"
)
_PUBLISH_COLUMNS = (
    "id, work_id, draft_id, platform, content_type, title, content, content_version, content_hash, "
    "status, review_status, confirmed_by, published_url, external_action, failure_reason, "
    "published_at, created_at, updated_at"
)
_WORK_SELECT = """
SELECT w.id, w.inheritor_id, ip.user_id AS inheritor_user_id, w.title, w.description,
       w.craft_type, w.sub_type, w.style_tags, w.status, w.review_status,
       w.price_min, w.price_max, w.price, w.view_count, w.like_count, w.favorite_count,
       w.version, w.published_at, w.archived_at, w.deleted_at, w.created_at, w.updated_at,
       ip.real_name AS display_name, u.avatar_url, ip.is_certified
FROM works w
JOIN inheritor_profiles ip ON ip.id = w.inheritor_id
JOIN users u ON u.id = ip.user_id
"""
_DRAFT_UPDATE_FIELDS = frozenset(
    {"title", "content", "tone", "status", "review_status", "reject_reason", "word_count", "content_hash"}
)


def _draft_from_row(row: Mapping[str, Any]) -> CopyDraftRecord:
    return CopyDraftRecord(**dict(row))


def _record_from_row(row: Mapping[str, Any]) -> PublishRecordData:
    return PublishRecordData(**dict(row))


class SqlAlchemyPublishStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None:
        query = text("SELECT id, is_certified FROM inheritor_profiles WHERE user_id = :user_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        return (int(row["id"]), bool(row["is_certified"])) if row else None

    async def get_work(self, work_id: int) -> WorkRecord | None:
        async with self._database.session_factory() as session:
            row = (
                (await session.execute(text(f"{_WORK_SELECT} WHERE w.id = :work_id"), {"work_id": work_id}))
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        data = dict(row)
        data["style_tags"] = list(data.get("style_tags") or [])
        return WorkRecord(**data)

    async def create_draft(self, record: CopyDraftRecord, *, now: datetime) -> CopyDraftRecord:
        query = text(
            "INSERT INTO copy_drafts "
            "(work_id, session_id, content_type, title, content, tone, status, review_status, source, "
            "version, word_count, content_hash, created_at, updated_at) "
            "VALUES (:work_id, :session_id, :content_type, :title, :content, :tone, :status, "
            ":review_status, :source, :version, :word_count, :content_hash, :now, :now) "
            f"RETURNING {_DRAFT_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "work_id": record.work_id,
                            "session_id": record.session_id,
                            "content_type": record.content_type,
                            "title": record.title,
                            "content": record.content,
                            "tone": record.tone,
                            "status": record.status,
                            "review_status": record.review_status,
                            "source": record.source,
                            "version": record.version,
                            "word_count": record.word_count,
                            "content_hash": record.content_hash,
                            "now": now,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        return _draft_from_row(row)

    async def get_draft(self, draft_id: int) -> CopyDraftRecord | None:
        query = text(f"SELECT {_DRAFT_COLUMNS} FROM copy_drafts WHERE id = :draft_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"draft_id": draft_id})).mappings().one_or_none()
        return _draft_from_row(row) if row else None

    async def update_draft(
        self,
        *,
        draft_id: int,
        expected_version: int,
        changes: dict[str, Any],
        now: datetime,
    ) -> CopyDraftRecord:
        sets: list[str] = []
        params: dict[str, Any] = {"draft_id": draft_id, "expected_version": expected_version, "now": now}
        for key, value in changes.items():
            if key not in _DRAFT_UPDATE_FIELDS:
                raise ValueError(f"不支持更新的草稿字段：{key}")
            sets.append(f"{key} = :{key}")
            params[key] = value
        sets.extend(["version = version + 1", "updated_at = :now"])
        query = text(
            f"UPDATE copy_drafts SET {', '.join(sets)} WHERE id = :draft_id AND version = :expected_version "
            f"RETURNING {_DRAFT_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (await session.execute(query, params)).mappings().one_or_none()
            if row is None:
                await session.rollback()
                raise ApiError(409, 40903, "草稿状态或版本冲突，请刷新后重试")
            await session.commit()
        return _draft_from_row(row)

    async def list_drafts(self, query: dict[str, Any]) -> tuple[list[CopyDraftRecord], int]:
        where = ["w.deleted_at IS NULL"]
        params: dict[str, Any] = {"limit": query["page_size"], "offset": (query["page"] - 1) * query["page_size"]}
        if query.get("owner_user_id") is not None:
            where.append("ip.user_id = :owner_user_id")
            params["owner_user_id"] = query["owner_user_id"]
        if query.get("work_id") is not None:
            where.append("d.work_id = :work_id")
            params["work_id"] = query["work_id"]
        if query.get("content_type"):
            where.append("d.content_type = :content_type")
            params["content_type"] = query["content_type"]
        if query.get("status"):
            where.append("d.status = :status")
            params["status"] = query["status"]
        clause = " AND ".join(where)
        order = "d.updated_at DESC, d.id DESC" if query["sort"] == "updated_at_desc" else "d.created_at DESC, d.id DESC"
        base_from = (
            "FROM copy_drafts d JOIN works w ON w.id = d.work_id JOIN inheritor_profiles ip ON ip.id = w.inheritor_id"
        )
        count_query = text(f"SELECT COUNT(*) {base_from} WHERE {clause}")
        draft_columns = ", ".join(f"d.{column.strip()}" for column in _DRAFT_COLUMNS.split(","))
        data_query = text(
            f"SELECT {draft_columns} {base_from} WHERE {clause} ORDER BY {order} LIMIT :limit OFFSET :offset"
        )
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_draft_from_row(row) for row in rows], total

    async def confirm_publish(
        self,
        *,
        draft_id: int,
        expected_draft_version: int,
        draft_changes: dict[str, Any],
        record: PublishRecordData,
        work_update: dict[str, Any] | None,
        now: datetime,
    ) -> tuple[CopyDraftRecord, PublishRecordData]:
        sets: list[str] = []
        draft_params: dict[str, Any] = {
            "draft_id": draft_id,
            "expected_version": expected_draft_version,
            "now": now,
        }
        for key, value in draft_changes.items():
            if key not in _DRAFT_UPDATE_FIELDS:
                raise ValueError(f"不支持的草稿确认字段：{key}")
            sets.append(f"{key} = :{key}")
            draft_params[key] = value
        sets.extend(["version = version + 1", "updated_at = :now"])
        draft_query = text(
            f"UPDATE copy_drafts SET {', '.join(sets)} WHERE id = :draft_id AND version = :expected_version "
            f"RETURNING {_DRAFT_COLUMNS}"
        )
        record_query = text(
            "INSERT INTO publish_records "
            "(work_id, draft_id, platform, content_type, title, content, content_version, content_hash, "
            "status, review_status, confirmed_by, published_url, external_action, failure_reason, "
            "published_at, created_at, updated_at) "
            "VALUES (:work_id, :draft_id, :platform, :content_type, :title, :content, :content_version, "
            ":content_hash, :status, :review_status, :confirmed_by, :published_url, :external_action, "
            ":failure_reason, :published_at, :now, :now) "
            f"RETURNING {_PUBLISH_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            draft_row = (await session.execute(draft_query, draft_params)).mappings().one_or_none()
            if draft_row is None:
                await session.rollback()
                raise ApiError(409, 40903, "草稿内容已变化，旧确认失效，请重新确认")
            if work_update is not None:
                work_row = (
                    await session.execute(
                        text(
                            "UPDATE works SET status = :new_status, review_status = :review_status, "
                            "published_at = :published_at, version = version + 1, updated_at = :now "
                            "WHERE id = :work_id AND status = :expected_status AND deleted_at IS NULL RETURNING id"
                        ),
                        {
                            "new_status": work_update["new_status"],
                            "review_status": work_update["review_status"],
                            "published_at": work_update["published_at"],
                            "now": now,
                            "work_id": record.work_id,
                            "expected_status": work_update["expected_status"],
                        },
                    )
                ).scalar_one_or_none()
                if work_row is None:
                    await session.rollback()
                    raise ApiError(409, 40903, "作品当前状态不允许发布或已被并发修改")
            record_row = (
                (
                    await session.execute(
                        record_query,
                        {
                            "work_id": record.work_id,
                            "draft_id": record.draft_id,
                            "platform": record.platform,
                            "content_type": record.content_type,
                            "title": record.title,
                            "content": record.content,
                            "content_version": record.content_version,
                            "content_hash": record.content_hash,
                            "status": record.status,
                            "review_status": record.review_status,
                            "confirmed_by": record.confirmed_by,
                            "published_url": record.published_url,
                            "external_action": record.external_action,
                            "failure_reason": record.failure_reason,
                            "published_at": record.published_at,
                            "now": now,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        return _draft_from_row(draft_row), _record_from_row(record_row)

    async def list_publish_records(self, query: dict[str, Any]) -> tuple[list[PublishRecordData], int]:
        where = ["w.deleted_at IS NULL"]
        params: dict[str, Any] = {"limit": query["page_size"], "offset": (query["page"] - 1) * query["page_size"]}
        if query.get("owner_user_id") is not None:
            where.append("ip.user_id = :owner_user_id")
            params["owner_user_id"] = query["owner_user_id"]
        if query.get("work_id") is not None:
            where.append("p.work_id = :work_id")
            params["work_id"] = query["work_id"]
        if query.get("platform"):
            where.append("p.platform = :platform")
            params["platform"] = query["platform"]
        if query.get("status"):
            where.append("p.status = :status")
            params["status"] = query["status"]
        clause = " AND ".join(where)
        base_from = (
            "FROM publish_records p JOIN works w ON w.id = p.work_id "
            "JOIN inheritor_profiles ip ON ip.id = w.inheritor_id"
        )
        count_query = text(f"SELECT COUNT(*) {base_from} WHERE {clause}")
        columns = ", ".join(f"p.{c.strip()}" for c in _PUBLISH_COLUMNS.split(","))
        data_query = text(
            f"SELECT {columns} {base_from} WHERE {clause} "
            "ORDER BY p.created_at DESC, p.id DESC LIMIT :limit OFFSET :offset"
        )
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_record_from_row(row) for row in rows], total
