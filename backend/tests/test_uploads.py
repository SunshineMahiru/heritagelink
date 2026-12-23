"""图片上传与对象存储适配测试（P3-03）：安全校验、签名 URL、限流与接口权限。"""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.auth import get_current_principal
from app.api.works import get_upload_service
from app.core.config import Settings
from app.core.errors import ApiError
from app.core.rate_limit import InMemoryRateLimiter
from app.main import create_app
from app.services.images import ImageValidationError, sanitize_image
from app.services.uploads import UploadService
from app.services.works import WorkImageRecord, WorkRecord, serialize_work
from app.storage.objects import LocalObjectStorage

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


def _image_bytes(fmt: str = "JPEG", size: tuple[int, int] = (320, 280), color=(40, 90, 160)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def _principal(role: str = "inheritor", user_id: int = 1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


class InMemoryUploadStore:
    def __init__(self) -> None:
        self.profile: tuple[int, bool] | None = (10, True)
        self.images: dict[int, WorkImageRecord] = {}
        self._next_id = 1

    async def get_inheritor_profile(self, user_id: int):
        return self.profile

    async def create_image(self, record: WorkImageRecord) -> WorkImageRecord:
        saved = replace(record, id=self._next_id)
        self._next_id += 1
        self.images[saved.id] = saved
        return saved

    async def delete_image_record(self, image_id: int, owner_user_id: int) -> None:
        self.images.pop(image_id, None)


def _service(tmp_path, *, limiter=None):
    storage = LocalObjectStorage(tmp_path, secret="test-secret", public_base_url="http://testserver")
    store = InMemoryUploadStore()
    service = UploadService(
        store,
        storage,
        limiter=limiter,
        clock=lambda: NOW,
        max_upload_bytes=1024 * 1024,
        expire_hours=24,
        signed_url_ttl_seconds=3600,
    )
    return service, store, storage


def test_sanitize_image_reecodes_and_strips_metadata() -> None:
    raw = _image_bytes("JPEG", (640, 480))
    result = sanitize_image(raw)
    assert (result.width, result.height) == (640, 480)
    assert result.content_type == "image/jpeg"
    assert result.extension == ".jpg"
    assert result.file_size == len(result.cleaned) <= 1024 * 1024
    assert result.sha256 == __import__("hashlib").sha256(result.cleaned).hexdigest()
    # 清洗后的图片不含原始 EXIF 信息容器
    with Image.open(io.BytesIO(result.cleaned)) as reopened:
        assert reopened.size == (640, 480)
        assert "exif" not in reopened.info
    with Image.open(io.BytesIO(result.thumbnail)) as thumb:
        assert thumb.format == "JPEG"
        assert max(thumb.size) <= 512


@pytest.mark.parametrize("fmt", ["PNG", "WEBP"])
def test_sanitize_image_supports_png_and_webp(fmt: str) -> None:
    result = sanitize_image(_image_bytes(fmt, (300, 300)))
    assert result.image_format == fmt.lower()
    assert result.width == 300


def test_sanitize_image_rejects_unsafe_inputs() -> None:
    with pytest.raises(ImageValidationError) as exc_info:
        sanitize_image(b"")
    assert "为空" in str(exc_info.value)

    with pytest.raises(ImageValidationError):
        sanitize_image(b"GIF89a" + b"0" * 100)

    with pytest.raises(ImageValidationError):
        sanitize_image(b"\x89PNG\r\n\x1a\n" + b"0" * (1024 * 1024))

    truncated = _image_bytes("PNG", (300, 300))[:60]
    with pytest.raises(ImageValidationError):
        sanitize_image(truncated)

    with pytest.raises(ImageValidationError) as exc_info:
        sanitize_image(_image_bytes("JPEG", (200, 300)))
    assert "256~8192" in str(exc_info.value)


def test_upload_service_stores_private_objects_and_returns_signed_urls(tmp_path) -> None:
    service, store, storage = _service(tmp_path)
    data = __import__("asyncio").run(service.upload(_principal(), raw=_image_bytes("PNG", (400, 320))))

    assert data["image_id"] == 1
    assert data["owner_user_id"] == 1
    assert data["purpose"] == "work"
    assert data["width"] == 400 and data["height"] == 320
    assert data["expires_at"] == "2026-12-23T10:00:00Z"
    assert data["original_url"].startswith("http://testserver/api/v1/files/work/users/1/")
    assert "expires=" in data["original_url"] and "signature=" in data["original_url"]
    assert data["thumbnail_url"].startswith("http://testserver/api/v1/files/derived/users/1/")

    saved = store.images[1]
    assert saved.original_url.startswith("/api/v1/files/work/users/1/")
    assert saved.sha256 and len(saved.sha256) == 64
    # 规范对象键不使用原文件名，桶目录下确实写入私有对象
    object_key = saved.original_url.removeprefix("/api/v1/files/work/")
    assert (tmp_path / "work" / object_key).is_file()
    assert (tmp_path / "derived" / saved.thumbnail_url.removeprefix("/api/v1/files/derived/")).is_file()
    # 签名可校验，篡改后失效
    from urllib.parse import parse_qs, urlparse

    parsed = urlparse(data["original_url"])
    query = parse_qs(parsed.query)
    assert storage.verify_signature(
        object_key, bucket="work", expires=int(query["expires"][0]), signature=query["signature"][0]
    )
    assert not storage.verify_signature(object_key, bucket="work", expires=int(query["expires"][0]), signature="0" * 64)


def test_upload_service_permissions_purpose_and_rate_limit(tmp_path) -> None:
    limiter = InMemoryRateLimiter(clock=lambda: NOW.timestamp())
    service, store, _ = _service(tmp_path, limiter=limiter)

    with pytest.raises(ApiError) as exc_info:
        __import__("asyncio").run(service.upload(_principal(role="buyer"), raw=_image_bytes()))
    assert exc_info.value.code == 40301

    store.profile = None
    with pytest.raises(ApiError) as exc_info:
        __import__("asyncio").run(service.upload(_principal(), raw=_image_bytes()))
    assert exc_info.value.code == 40302
    store.profile = (10, True)

    with pytest.raises(ApiError) as exc_info:
        __import__("asyncio").run(service.upload(_principal(), raw=_image_bytes(), purpose="other"))
    assert exc_info.value.code == 40001

    with pytest.raises(ApiError) as exc_info:
        __import__("asyncio").run(service.upload(_principal(), raw=b"not-an-image"))
    assert exc_info.value.code == 40003

    import asyncio

    for _ in range(50):
        asyncio.run(service.upload(_principal(), raw=_image_bytes("JPEG", (256, 256))))
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.upload(_principal(), raw=_image_bytes("JPEG", (256, 256))))
    assert exc_info.value.code == 42901
    assert "Retry-After" in exc_info.value.headers


def test_upload_api_and_signed_file_download(tmp_path) -> None:
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key="test-secret", upload_dir=str(tmp_path))
    app = create_app(settings)
    store = InMemoryUploadStore()
    storage = LocalObjectStorage(tmp_path, secret="test-secret", public_base_url="http://testserver")
    app.state.object_storage = storage
    service = UploadService(store, storage, limiter=InMemoryRateLimiter(), clock=lambda: NOW)
    app.dependency_overrides[get_current_principal] = lambda: _principal()
    app.dependency_overrides[get_upload_service] = lambda: service

    client = TestClient(app)
    response = client.post(
        "/api/v1/works/upload-image",
        files={"file": ("photo.png", _image_bytes("PNG", (320, 320)), "image/png")},
        data={"purpose": "work"},
    )
    assert response.status_code == 201, response.text
    body = response.json()["data"]
    assert body["image_id"] == 1 and body["width"] == 320 and body["purpose"] == "work"

    from urllib.parse import urlparse

    original = urlparse(body["original_url"])
    downloaded = client.get(f"{original.path}?{original.query}")
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "image/png"
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(downloaded.content)) as image:
        assert image.size == (320, 320)

    tampered = client.get(f"{original.path}?{original.query[:-4]}0000")
    assert tampered.status_code in {401, 404}

    # 未签名请求不得读取私有对象
    unsigned = client.get(original.path)
    assert unsigned.status_code == 400


def test_serialize_work_signs_stored_image_urls() -> None:
    record = WorkRecord(
        id=1,
        inheritor_id=10,
        inheritor_user_id=1,
        title="青花梅瓶",
        craft_type="ceramic",
        sub_type="blue_and_white",
        display_name="张三",
    )
    image = WorkImageRecord(
        id=5,
        owner_user_id=1,
        work_id=1,
        original_url="/api/v1/files/work/users/1/a.png",
        thumbnail_url="/api/v1/files/derived/users/1/a_thumb.jpg",
        width=300,
        height=300,
        file_size=10,
        is_primary=True,
    )

    def signer(url):
        return f"signed:{url}" if url else url

    payload = serialize_work(record, [image], detail=True, url_signer=signer)
    assert payload["primary_image"]["original_url"] == "signed:/api/v1/files/work/users/1/a.png"
    assert payload["images"][0]["thumbnail_url"] == "signed:/api/v1/files/derived/users/1/a_thumb.jpg"
