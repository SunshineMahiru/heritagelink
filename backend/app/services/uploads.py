"""作品图片上传服务（P3-03，接口规范 3.3 / 系统架构 5.5）。

- 仅已认证传承人可上传，所有者由认证上下文确定；
- 上传成功才计入每用户 50 次/小时限流；
- 对象键使用 UUID 随机生成并写入私有存储，数据库保存规范路径，响应返回短期签名 URL；
- 未绑定图片默认 24 小时过期。
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from app.core.errors import ApiError
from app.core.permissions import require_inheritor
from app.services.images import ImageValidationError, sanitize_image
from app.services.works import WorkImageRecord, format_time
from app.storage import ObjectStorage, ObjectStorageError

UPLOAD_RATE_LIMIT = 50
UPLOAD_RATE_WINDOW_SECONDS = 3600
ALLOWED_PURPOSES = ("work", "certification")


class UploadStore(Protocol):
    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None: ...

    async def create_image(self, record: WorkImageRecord) -> WorkImageRecord: ...

    async def delete_image_record(self, image_id: int, owner_user_id: int) -> None: ...


class UploadRateLimiter(Protocol):
    async def peek(self, key: str, limit: int, window_seconds: int) -> Any: ...

    async def consume(self, key: str, limit: int, window_seconds: int) -> Any: ...


class UploadService:
    def __init__(
        self,
        store: UploadStore,
        storage: ObjectStorage,
        *,
        limiter: UploadRateLimiter | None = None,
        clock: Callable[[], datetime] | None = None,
        max_upload_bytes: int = 1024 * 1024,
        expire_hours: int = 24,
        signed_url_ttl_seconds: int = 3600,
    ) -> None:
        self._store = store
        self._storage = storage
        self._limiter = limiter
        self._clock = clock or (lambda: datetime.now(UTC))
        self._max_upload_bytes = max_upload_bytes
        self._expire_hours = expire_hours
        self._signed_ttl = signed_url_ttl_seconds

    async def upload(self, principal: Any, *, raw: bytes, purpose: str = "work") -> dict[str, Any]:
        require_inheritor(principal)
        if purpose not in ALLOWED_PURPOSES:
            raise ApiError(400, 40001, "图片用途不合法")
        profile = await self._store.get_inheritor_profile(principal.user.id)
        if profile is None or not profile[1]:
            raise ApiError(403, 40302, "传承人认证状态不满足要求")

        limit_key = f"upload:{principal.user.id}"
        if self._limiter is not None:
            preview = await self._limiter.peek(limit_key, UPLOAD_RATE_LIMIT, UPLOAD_RATE_WINDOW_SECONDS)
            if not preview.allowed:
                raise ApiError(429, 42901, "图片上传过于频繁，请稍后再试", headers=preview.headers())

        try:
            sanitized = sanitize_image(raw, max_bytes=self._max_upload_bytes)
        except ImageValidationError as exc:
            raise ApiError(400, 40003, str(exc)) from exc

        token = uuid.uuid4().hex
        original_key = f"users/{principal.user.id}/{token}{sanitized.extension}"
        thumbnail_key = f"users/{principal.user.id}/{token}_thumb.jpg"
        try:
            await self._storage.put(original_key, sanitized.cleaned, sanitized.content_type, bucket="work")
            await self._storage.put(thumbnail_key, sanitized.thumbnail, "image/jpeg", bucket="derived")
        except (ObjectStorageError, ValueError, OSError) as exc:
            await self._cleanup_objects(original_key, thumbnail_key)
            raise ApiError(503, 50301, "对象存储暂不可用") from exc

        now = self._clock()
        record = WorkImageRecord(
            id=0,
            owner_user_id=principal.user.id,
            purpose=purpose,
            original_url=self._storage.canonical_url(original_key, bucket="work"),
            thumbnail_url=self._storage.canonical_url(thumbnail_key, bucket="derived"),
            width=sanitized.width,
            height=sanitized.height,
            file_size=sanitized.file_size,
            sha256=sanitized.sha256,
            expires_at=now + timedelta(hours=self._expire_hours),
        )
        try:
            saved = await self._store.create_image(record)
        except Exception:
            await self._cleanup_objects(original_key, thumbnail_key)
            raise

        if self._limiter is not None:
            await self._limiter.consume(limit_key, UPLOAD_RATE_LIMIT, UPLOAD_RATE_WINDOW_SECONDS)

        return {
            "image_id": saved.id,
            "owner_user_id": saved.owner_user_id,
            "purpose": saved.purpose,
            "original_url": self._storage.signed_url(original_key, bucket="work", ttl_seconds=self._signed_ttl),
            "thumbnail_url": self._storage.signed_url(thumbnail_key, bucket="derived", ttl_seconds=self._signed_ttl),
            "width": saved.width,
            "height": saved.height,
            "file_size": saved.file_size,
            "expires_at": format_time(saved.expires_at),
        }

    async def _cleanup_objects(self, original_key: str, thumbnail_key: str) -> None:
        try:
            await self._storage.delete(original_key, bucket="work")
            await self._storage.delete(thumbnail_key, bucket="derived")
        except Exception:  # noqa: BLE001 - 清理失败不覆盖原始错误，后续由清理任务处理
            return
