"""基础对象存储的数据访问（P3-03 上传图片记录）。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from app.db.session import Database
from app.services.works import WorkImageRecord

_IMAGE_COLUMNS = (
    "id, owner_user_id, work_id, purpose, original_url, thumbnail_url, sort_order, is_primary, "
    "width, height, file_size, sha256, expires_at"
)


def _image_from_row(row: Any) -> WorkImageRecord:
    return WorkImageRecord(**dict(row))


class SqlAlchemyUploadStore:
    """待绑定图片写入与传承人档案查询。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None:
        query = text("SELECT id, is_certified FROM inheritor_profiles WHERE user_id = :user_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        return (int(row["id"]), bool(row["is_certified"])) if row else None

    async def create_image(self, record: WorkImageRecord) -> WorkImageRecord:
        query = text(
            "INSERT INTO work_images "
            "(owner_user_id, purpose, original_url, thumbnail_url, width, height, file_size, sha256, expires_at) "
            "VALUES (:owner_user_id, :purpose, :original_url, :thumbnail_url, :width, :height, "
            ":file_size, :sha256, :expires_at) "
            f"RETURNING {_IMAGE_COLUMNS}"
        )
        async with self._database.session_factory() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "owner_user_id": record.owner_user_id,
                            "purpose": record.purpose,
                            "original_url": record.original_url,
                            "thumbnail_url": record.thumbnail_url,
                            "width": record.width,
                            "height": record.height,
                            "file_size": record.file_size,
                            "sha256": record.sha256,
                            "expires_at": record.expires_at,
                        },
                    )
                )
                .mappings()
                .one()
            )
            await session.commit()
        return _image_from_row(row)

    async def delete_image_record(self, image_id: int, owner_user_id: int) -> None:
        query = text("DELETE FROM work_images WHERE id = :image_id AND owner_user_id = :owner_user_id")
        async with self._database.session_factory() as session:
            await session.execute(query, {"image_id": image_id, "owner_user_id": owner_user_id})
            await session.commit()
