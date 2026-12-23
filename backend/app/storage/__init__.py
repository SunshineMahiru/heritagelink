"""对象存储适配：本地文件系统（开发/测试）与 S3 兼容 MinIO（部署）。"""

from __future__ import annotations

from typing import Protocol


class ObjectStorageError(RuntimeError):
    """对象存储不可用或写入失败。"""


class ObjectStorage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str, *, bucket: str = "work") -> None: ...

    async def get(self, key: str, *, bucket: str = "work") -> bytes | None: ...

    async def delete(self, key: str, *, bucket: str = "work") -> None: ...

    def canonical_url(self, key: str, *, bucket: str = "work") -> str: ...

    def signed_url(self, key: str, *, bucket: str = "work", ttl_seconds: int | None = None) -> str: ...

    def sign_stored_url(self, url: str | None, *, ttl_seconds: int | None = None) -> str | None: ...

    def verify_signature(self, key: str, *, bucket: str, expires: int, signature: str) -> bool: ...
