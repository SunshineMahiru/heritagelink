"""对象存储实现。

- ``LocalObjectStorage``：本地私有目录，对象键随机生成，通过带 HMAC-SHA256 签名的
  短期 URL 经后端代理读取；测试与无 MinIO 环境使用。
- ``S3ObjectStorage``：通过 MinIO SDK 写入私有 Bucket，返回 MinIO 短期预签名 URL；
  数据库只保存 ``/api/v1/files/{bucket}/{key}`` 规范路径，响应时再签名。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import time
from pathlib import Path

from app.core.config import Settings
from app.storage import ObjectStorageError

ALLOWED_BUCKETS = frozenset({"work", "derived", "knowledge"})
_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def media_type_for_key(key: str) -> str:
    suffix = Path(key).suffix.lower()
    return _MEDIA_TYPES.get(suffix, "application/octet-stream")


def _validate_key(key: str) -> str:
    normalized = key.replace("\\", "/").lstrip("/")
    if not normalized or ".." in normalized.split("/") or normalized.startswith("/"):
        raise ValueError("非法对象键")
    return normalized


def _validate_bucket(bucket: str) -> str:
    if bucket not in ALLOWED_BUCKETS:
        raise ValueError("非法存储桶")
    return bucket


class LocalObjectStorage:
    """本地私有对象目录 + 后端签名访问端点。"""

    def __init__(
        self,
        root: str | Path,
        *,
        secret: str,
        public_base_url: str,
        default_ttl_seconds: int = 3600,
        clock: object | None = None,
    ) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._secret = secret.encode("utf-8")
        self._public_base_url = public_base_url.rstrip("/")
        self._default_ttl = default_ttl_seconds
        self._clock = clock or time.time

    @property
    def root(self) -> Path:
        return self._root

    def _path(self, bucket: str, key: str) -> Path:
        safe_bucket = _validate_bucket(bucket)
        safe_key = _validate_key(key)
        path = (self._root / safe_bucket / safe_key).resolve()
        base = (self._root / safe_bucket).resolve()
        if base not in path.parents and path != base:
            raise ValueError("对象键越出存储目录")
        return path

    async def put(self, key: str, data: bytes, content_type: str, *, bucket: str = "work") -> None:
        try:
            path = self._path(bucket, key)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            await asyncio.to_thread(tmp.write_bytes, data)
            await asyncio.to_thread(tmp.replace, path)
        except OSError as exc:
            raise ObjectStorageError("对象写入失败") from exc

    async def get(self, key: str, *, bucket: str = "work") -> bytes | None:
        try:
            path = self._path(bucket, key)
        except ValueError:
            return None
        if not path.is_file():
            return None
        return await asyncio.to_thread(path.read_bytes)

    async def delete(self, key: str, *, bucket: str = "work") -> None:
        try:
            path = self._path(bucket, key)
        except ValueError:
            return
        try:
            await asyncio.to_thread(path.unlink, False)
        except OSError:
            return

    def canonical_url(self, key: str, *, bucket: str = "work") -> str:
        return f"/api/v1/files/{_validate_bucket(bucket)}/{_validate_key(key)}"

    def _signature(self, bucket: str, key: str, expires: int) -> str:
        payload = f"{bucket}:{key}:{expires}".encode()
        return hmac.new(self._secret, payload, hashlib.sha256).hexdigest()

    def signed_url(self, key: str, *, bucket: str = "work", ttl_seconds: int | None = None) -> str:
        safe_bucket = _validate_bucket(bucket)
        safe_key = _validate_key(key)
        expires = int(self._clock()) + (ttl_seconds or self._default_ttl)
        signature = self._signature(safe_bucket, safe_key, expires)
        return (
            f"{self._public_base_url}{self.canonical_url(safe_key, bucket=safe_bucket)}"
            f"?expires={expires}&signature={signature}"
        )

    def sign_stored_url(self, url: str | None, *, ttl_seconds: int | None = None) -> str | None:
        if not url:
            return None
        prefix = "/api/v1/files/"
        if not url.startswith(prefix):
            return url
        rest = url[len(prefix) :].split("?", 1)[0]
        parts = rest.split("/", 1)
        if len(parts) != 2:
            return url
        bucket, key = parts
        if bucket not in ALLOWED_BUCKETS or not key:
            return url
        return self.signed_url(key, bucket=bucket, ttl_seconds=ttl_seconds)

    def verify_signature(self, key: str, *, bucket: str, expires: int, signature: str) -> bool:
        if bucket not in ALLOWED_BUCKETS:
            return False
        try:
            safe_key = _validate_key(key)
        except ValueError:
            return False
        if expires < int(self._clock()):
            return False
        expected = self._signature(bucket, safe_key, expires)
        return hmac.compare_digest(expected, signature)


class S3ObjectStorage:
    """MinIO / S3 兼容私有 Bucket 存储。"""

    def __init__(
        self,
        *,
        endpoint: str,
        access_key: str,
        secret_key: str,
        secure: bool = False,
        public_base_url: str,
        default_ttl_seconds: int = 3600,
        buckets: dict[str, str] | None = None,
    ) -> None:
        from minio import Minio

        self._client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=secure)
        self._public_base_url = public_base_url.rstrip("/")
        self._default_ttl = default_ttl_seconds
        self._buckets = {
            "work": "heritage-works",
            "derived": "heritage-derived",
            "knowledge": "heritage-knowledge",
            **(buckets or {}),
        }

    def _bucket_name(self, bucket: str) -> str:
        safe = _validate_bucket(bucket)
        return self._buckets[safe]

    async def put(self, key: str, data: bytes, content_type: str, *, bucket: str = "work") -> None:
        safe_key = _validate_key(key)
        try:
            await asyncio.to_thread(
                self._client.put_object,
                self._bucket_name(bucket),
                safe_key,
                io.BytesIO(data),
                length=len(data),
                content_type=content_type,
            )
        except Exception as exc:  # noqa: BLE001 - SDK 异常统一转换为存储不可用
            raise ObjectStorageError("对象写入失败") from exc

    async def get(self, key: str, *, bucket: str = "work") -> bytes | None:
        safe_key = _validate_key(key)

        def _read() -> bytes | None:
            response = None
            try:
                response = self._client.get_object(self._bucket_name(bucket), safe_key)
                return response.read()
            except Exception:  # noqa: BLE001 - 对象不存在或存储不可用统一返回 None
                return None
            finally:
                if response is not None:
                    response.close()
                    response.release_conn()

        return await asyncio.to_thread(_read)

    async def delete(self, key: str, *, bucket: str = "work") -> None:
        safe_key = _validate_key(key)
        try:
            await asyncio.to_thread(self._client.remove_object, self._bucket_name(bucket), safe_key)
        except Exception:  # noqa: BLE001 - 清理失败不阻断主流程
            return

    def canonical_url(self, key: str, *, bucket: str = "work") -> str:
        return f"/api/v1/files/{_validate_bucket(bucket)}/{_validate_key(key)}"

    def signed_url(self, key: str, *, bucket: str = "work", ttl_seconds: int | None = None) -> str:
        from datetime import timedelta

        return self._client.presigned_get_object(
            self._bucket_name(bucket),
            _validate_key(key),
            expires=timedelta(seconds=ttl_seconds or self._default_ttl),
        )

    def sign_stored_url(self, url: str | None, *, ttl_seconds: int | None = None) -> str | None:
        if not url:
            return None
        prefix = "/api/v1/files/"
        if not url.startswith(prefix):
            return url
        rest = url[len(prefix) :].split("?", 1)[0]
        parts = rest.split("/", 1)
        if len(parts) != 2 or parts[0] not in ALLOWED_BUCKETS or not parts[1]:
            return url
        return self.signed_url(parts[1], bucket=parts[0], ttl_seconds=ttl_seconds)

    def verify_signature(self, key: str, *, bucket: str, expires: int, signature: str) -> bool:
        # S3 模式由 MinIO 校验预签名 URL，后端不暴露本地文件代理入口。
        return False


def build_object_storage(settings: Settings) -> LocalObjectStorage | S3ObjectStorage:
    """按配置构造对象存储：开发默认本地目录，生产通过 STORAGE_BACKEND=s3 使用 MinIO。"""

    public_base_url = settings.app_base_url.rstrip("/")
    ttl = settings.signed_url_ttl_seconds
    if settings.storage_backend == "s3":
        if not settings.minio_endpoint or not settings.minio_access_key or not settings.minio_secret_key:
            raise ValueError("STORAGE_BACKEND=s3 时必须配置 MINIO_ENDPOINT、MINIO_ACCESS_KEY、MINIO_SECRET_KEY")
        return S3ObjectStorage(
            endpoint=settings.minio_endpoint.removeprefix("http://").removeprefix("https://"),
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
            public_base_url=public_base_url,
            default_ttl_seconds=ttl,
            buckets={
                "work": settings.minio_work_bucket,
                "derived": settings.minio_derived_bucket,
                "knowledge": settings.minio_knowledge_bucket,
            },
        )
    secret = settings.file_signing_secret
    if not secret:
        if settings.app_env == "production":
            raise ValueError("生产环境本地对象存储必须配置 FILE_SIGNING_SECRET")
        secret = settings.jwt_secret_key or "heritage-link-dev-file-signing-secret"
    return LocalObjectStorage(
        settings.resolved_upload_dir,
        secret=secret,
        public_base_url=public_base_url,
        default_ttl_seconds=ttl,
    )
