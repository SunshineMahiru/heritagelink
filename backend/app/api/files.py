"""签名文件读取接口（本地对象存储适配）。

对象键与签名均由服务端生成，签名绑定 bucket、key 与过期时间；响应禁止浏览器嗅探类型，
并以私有缓存控制，不提供目录枚举。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.core.errors import ApiError
from app.storage import ObjectStorage
from app.storage.objects import ALLOWED_BUCKETS, media_type_for_key

router = APIRouter(prefix="/api/v1/files", tags=["files"])


def get_object_storage(request: Request) -> ObjectStorage:
    return request.app.state.object_storage


@router.get("/{bucket}/{key:path}", status_code=200)
async def download_file(
    bucket: str,
    key: str,
    expires: Annotated[int, Query()],
    signature: Annotated[str, Query()],
    storage: Annotated[ObjectStorage, Depends(get_object_storage)] = ...,
) -> Response:
    if bucket not in ALLOWED_BUCKETS or "/" not in key:
        raise ApiError(404, 40401, "资源不存在")
    if not storage.verify_signature(key, bucket=bucket, expires=expires, signature=signature):
        raise ApiError(401, 40102, "文件签名无效或已过期")
    content = await storage.get(key, bucket=bucket)
    if content is None:
        raise ApiError(404, 40401, "资源不存在")
    return Response(
        content=content,
        media_type=media_type_for_key(key),
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=60",
        },
    )
