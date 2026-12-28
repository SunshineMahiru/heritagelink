"""作品模块 PostgreSQL 数据访问（P3-03）。

使用参数化原生 SQL 与初始迁移 ``0001_initial_schema`` 对齐；创建/更新/绑定图片
在单个事务内完成，版本号条件更新防止并发覆盖。
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from app.core.errors import ApiError
from app.db.session import Database
from app.services.works import MINE_SORTS, PUBLIC_SORTS, WorkImageRecord, WorkRecord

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
_IMAGE_COLUMNS = (
    "id, owner_user_id, work_id, purpose, original_url, thumbnail_url, sort_order, is_primary, "
    "width, height, file_size, sha256, expires_at"
)
_UPDATE_FIELDS = frozenset({"title", "description", "craft_type", "sub_type", "style_tags", "status"})
_TRANSITION_FIELDS = frozenset({"archived_at", "published_at", "review_status", "price_min", "price_max", "price"})


def _work_from_row(row: Mapping[str, Any]) -> WorkRecord:
    data = dict(row)
    tags = data.get("style_tags") or []
    data["style_tags"] = list(tags)
    return WorkRecord(**data)


def _image_from_row(row: Mapping[str, Any]) -> WorkImageRecord:
    return WorkImageRecord(**dict(row))


class SqlAlchemyWorksStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None:
        query = text("SELECT id, is_certified FROM inheritor_profiles WHERE user_id = :user_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        return (int(row["id"]), bool(row["is_certified"])) if row else None

    async def get_work(self, work_id: int) -> WorkRecord | None:
        query = text(f"{_WORK_SELECT} WHERE w.id = :work_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"work_id": work_id})).mappings().one_or_none()
        return _work_from_row(row) if row else None

    async def images_for_work(self, work_id: int) -> list[WorkImageRecord]:
        query = text(
            f"SELECT {_IMAGE_COLUMNS} FROM work_images WHERE work_id = :work_id AND purpose = 'work' "
            "ORDER BY sort_order ASC, id ASC"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, {"work_id": work_id})).mappings().all()
        return [_image_from_row(row) for row in rows]

    async def images_by_ids(self, image_ids: list[int]) -> list[WorkImageRecord]:
        if not image_ids:
            return []
        query = text(f"SELECT {_IMAGE_COLUMNS} FROM work_images WHERE id = ANY(:image_ids)")
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, {"image_ids": image_ids})).mappings().all()
        return [_image_from_row(row) for row in rows]

    async def images_for_works(self, work_ids: list[int]) -> dict[int, list[WorkImageRecord]]:
        if not work_ids:
            return {}
        query = text(
            f"SELECT {_IMAGE_COLUMNS} FROM work_images WHERE work_id = ANY(:work_ids) AND purpose = 'work' "
            "ORDER BY work_id ASC, sort_order ASC, id ASC"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, {"work_ids": work_ids})).mappings().all()
        grouped: dict[int, list[WorkImageRecord]] = {}
        for row in rows:
            image = _image_from_row(row)
            if image.work_id is not None:
                grouped.setdefault(image.work_id, []).append(image)
        return grouped

    async def _bind_images(
        self,
        session: Any,
        *,
        work_id: int,
        owner_user_id: int,
        image_ids: list[int],
    ) -> None:
        bind_query = text(
            "UPDATE work_images SET work_id = :work_id, sort_order = :sort_order, is_primary = :is_primary "
            "WHERE id = :image_id AND owner_user_id = :owner_user_id AND work_id IS NULL AND purpose = 'work'"
        )
        for index, image_id in enumerate(image_ids):
            result = await session.execute(
                bind_query,
                {
                    "work_id": work_id,
                    "sort_order": index,
                    "is_primary": index == 0,
                    "image_id": image_id,
                    "owner_user_id": owner_user_id,
                },
            )
            if result.rowcount != 1:
                raise ApiError(400, 40001, "图片不存在、不属于当前用户或已绑定")

    async def create_work(
        self,
        *,
        inheritor_id: int,
        owner_user_id: int,
        title: str,
        description: str | None,
        craft_type: str,
        sub_type: str | None,
        style_tags: list[str],
        image_ids: list[int],
    ) -> WorkRecord:
        insert_query = text(
            "INSERT INTO works (inheritor_id, title, description, craft_type, sub_type, style_tags) "
            "VALUES (:inheritor_id, :title, :description, :craft_type, :sub_type, CAST(:style_tags AS varchar[])) "
            "RETURNING id"
        )
        async with self._database.session_factory() as session:
            work_id = (
                await session.execute(
                    insert_query,
                    {
                        "inheritor_id": inheritor_id,
                        "title": title,
                        "description": description,
                        "craft_type": craft_type,
                        "sub_type": sub_type,
                        "style_tags": list(style_tags),
                    },
                )
            ).scalar_one()
            await self._bind_images(session, work_id=work_id, owner_user_id=owner_user_id, image_ids=image_ids)
            await session.commit()
        record = await self.get_work(int(work_id))
        assert record is not None
        return record

    async def update_work(
        self,
        *,
        work_id: int,
        expected_version: int,
        changes: dict[str, Any],
        image_ids: list[int] | None,
        owner_user_id: int,
    ) -> WorkRecord:
        sets: list[str] = []
        params: dict[str, Any] = {"work_id": work_id, "expected_version": expected_version}
        for key, value in changes.items():
            if key not in _UPDATE_FIELDS:
                raise ValueError(f"不支持更新的作品字段：{key}")
            if key == "style_tags":
                sets.append("style_tags = CAST(:style_tags AS varchar[])")
            else:
                sets.append(f"{key} = :{key}")
            params[key] = list(value) if key == "style_tags" else value
        sets.append("version = version + 1")
        update_query = text(
            f"UPDATE works SET {', '.join(sets)} WHERE id = :work_id AND version = :expected_version "
            "AND deleted_at IS NULL RETURNING id"
        )
        async with self._database.session_factory() as session:
            updated_id = ((await session.execute(update_query, params)).scalar_one_or_none()) if sets else None
            if updated_id is None:
                raise ApiError(409, 40903, "作品状态或版本冲突，请刷新后重试")
            if image_ids is not None:
                await session.execute(
                    text(
                        "UPDATE work_images SET work_id = NULL, sort_order = 0, is_primary = FALSE "
                        "WHERE work_id = :work_id"
                    ),
                    {"work_id": work_id},
                )
                await self._bind_images(session, work_id=work_id, owner_user_id=owner_user_id, image_ids=image_ids)
            await session.commit()
        record = await self.get_work(work_id)
        assert record is not None
        return record

    async def soft_delete(self, work_id: int) -> None:
        async with self._database.session_factory() as session:
            await session.execute(
                text("UPDATE works SET deleted_at = now() WHERE id = :work_id AND deleted_at IS NULL"),
                {"work_id": work_id},
            )
            await session.commit()

    async def transition_status(
        self,
        *,
        work_id: int,
        expected_status: str,
        new_status: str,
        fields: dict[str, Any] | None = None,
    ) -> WorkRecord:
        sets = ["status = :new_status"]
        params: dict[str, Any] = {"work_id": work_id, "expected_status": expected_status, "new_status": new_status}
        for key, value in (fields or {}).items():
            if key not in _TRANSITION_FIELDS:
                raise ValueError(f"不支持的状态流转字段：{key}")
            sets.append(f"{key} = :{key}")
            params[key] = value
        query = text(
            f"UPDATE works SET {', '.join(sets)} WHERE id = :work_id AND status = :expected_status "
            "AND deleted_at IS NULL RETURNING id"
        )
        async with self._database.session_factory() as session:
            updated = (await session.execute(query, params)).scalar_one_or_none()
            if updated is None:
                raise ApiError(409, 40903, "作品当前状态不允许该操作")
            await session.commit()
        record = await self.get_work(work_id)
        assert record is not None
        return record

    async def list_works(self, query: dict[str, Any]) -> tuple[list[WorkRecord], int]:
        where = ["w.deleted_at IS NULL"]
        params: dict[str, Any] = {"limit": query["page_size"], "offset": (query["page"] - 1) * query["page_size"]}
        if query.get("public_only"):
            where.append("w.status = 'published' AND w.review_status IN ('not_required', 'approved')")
        if query.get("owner_user_id") is not None:
            where.append("ip.user_id = :owner_user_id")
            params["owner_user_id"] = query["owner_user_id"]
        if query.get("keyword"):
            where.append(
                "(w.title ILIKE :keyword OR COALESCE(w.description, '') ILIKE :keyword OR ip.real_name ILIKE :keyword)"
            )
            params["keyword"] = f"%{query['keyword']}%"
        if query.get("craft_type"):
            where.append("w.craft_type = :craft_type")
            params["craft_type"] = query["craft_type"]
        if query.get("sub_type"):
            where.append("w.sub_type = :sub_type")
            params["sub_type"] = query["sub_type"]
        if query.get("styles"):
            where.append("w.style_tags && CAST(:styles AS varchar[])")
            params["styles"] = list(query["styles"])
        if query.get("price_min") is not None:
            where.append("(w.price_max IS NULL OR w.price_max >= :price_min)")
            params["price_min"] = Decimal(query["price_min"])
        if query.get("price_max") is not None:
            where.append("(w.price_min IS NULL OR w.price_min <= :price_max)")
            params["price_max"] = Decimal(query["price_max"])
        if query.get("inheritor_id") is not None:
            where.append("w.inheritor_id = :inheritor_id")
            params["inheritor_id"] = query["inheritor_id"]
        if query.get("status"):
            where.append("w.status = :status")
            params["status"] = query["status"]
        if query.get("review_status"):
            where.append("w.review_status = :review_status")
            params["review_status"] = query["review_status"]

        clause = " AND ".join(where)
        sort_sql = PUBLIC_SORTS.get(query["sort"]) or MINE_SORTS[query["sort"]]
        count_query = text(
            "SELECT COUNT(*) FROM works w JOIN inheritor_profiles ip ON ip.id = w.inheritor_id " f"WHERE {clause}"
        )
        data_query = text(f"{_WORK_SELECT} WHERE {clause} ORDER BY {sort_sql} LIMIT :limit OFFSET :offset")
        async with self._database.session_factory() as session:
            total = int((await session.execute(count_query, params)).scalar_one())
            rows = (await session.execute(data_query, params)).mappings().all()
        return [_work_from_row(row) for row in rows], total

    async def similar_style_works(self, *, owner_user_id: int, work_id: int, limit: int) -> list[dict[str, Any]]:
        """读取 work_analysis.style_vector，按余弦距离返回同传承人的相似风格作品。"""

        query = text(
            "WITH source AS (SELECT style_vector FROM work_analysis "
            "WHERE work_id = :work_id AND style_vector IS NOT NULL) "
            "SELECT w.id AS work_id, w.title, w.craft_type, w.sub_type, w.status, "
            "1 - (a.style_vector <=> (SELECT style_vector FROM source)) AS similarity "
            "FROM work_analysis a JOIN works w ON w.id = a.work_id "
            "JOIN inheritor_profiles ip ON ip.id = w.inheritor_id "
            "WHERE a.style_vector IS NOT NULL AND w.id <> :work_id AND w.deleted_at IS NULL "
            "AND ip.user_id = :owner_user_id AND EXISTS (SELECT 1 FROM source) "
            "ORDER BY a.style_vector <=> (SELECT style_vector FROM source) ASC, w.id DESC LIMIT :limit"
        )
        async with self._database.session_factory() as session:
            rows = (
                (await session.execute(query, {"work_id": work_id, "owner_user_id": owner_user_id, "limit": limit}))
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]
