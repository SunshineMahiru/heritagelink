"""签名文件读取接口自动化用例（P4-03，接口规范 11.2 签名访问与文件安全）。

验证短期签名 URL 的正常读取、签名篡改/过期/缺参异常、非法桶与不存在对象的错误码，
以及私有缓存与禁止嗅探响应头。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from flow_support import FlowEnv

from app.api.files import get_object_storage
from app.storage.objects import LocalObjectStorage


@pytest.fixture()
def file_env(tmp_path: Path):
    env = FlowEnv()
    storage = LocalObjectStorage(
        tmp_path / "objects",
        secret="test-file-secret",
        public_base_url="http://localhost:8000",
    )
    env.app.dependency_overrides[get_object_storage] = lambda: storage
    env.storage = storage
    yield env
    env.close()


def _signed_parts(url: str) -> tuple[str, dict[str, str]]:
    parts = urlsplit(url)
    params = {key: values[0] for key, values in parse_qs(parts.query).items()}
    return parts.path, params


def test_signed_file_download_success(file_env: FlowEnv) -> None:
    asyncio.run(
        file_env.storage.put("2026/12/photo.jpg", b"\xff\xd8fake-jpeg", "image/jpeg")
    )
    url = file_env.storage.signed_url(
        "2026/12/photo.jpg", bucket="work", ttl_seconds=60
    )
    path, params = _signed_parts(url)
    assert path == "/api/v1/files/work/2026/12/photo.jpg"
    assert set(params) == {"expires", "signature"}

    response = file_env.client.get(path, params=params)
    assert response.status_code == 200
    assert response.content == b"\xff\xd8fake-jpeg"
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, max-age=60"


def test_signed_file_rejects_tampered_and_expired_signature(file_env: FlowEnv) -> None:
    asyncio.run(file_env.storage.put("2026/a.jpg", b"jpeg-bytes", "image/jpeg"))
    url = file_env.storage.signed_url("2026/a.jpg", ttl_seconds=60)
    path, params = _signed_parts(url)

    tampered = dict(params)
    tampered["signature"] = ("0" if params["signature"][0] != "0" else "1") + params[
        "signature"
    ][1:]
    bad_sig = file_env.client.get(path, params=tampered)
    assert bad_sig.status_code == 401 and bad_sig.json()["code"] == 40102

    tampered_expires = {**params, "expires": str(int(params["expires"]) + 3600)}
    bad_expires = file_env.client.get(path, params=tampered_expires)
    assert bad_expires.status_code == 401 and bad_expires.json()["code"] == 40102

    expired_url = file_env.storage.signed_url("2026/a.jpg", ttl_seconds=-1)
    expired_path, expired_params = _signed_parts(expired_url)
    expired = file_env.client.get(expired_path, params=expired_params)
    assert expired.status_code == 401 and expired.json()["code"] == 40102


def test_signed_file_missing_or_invalid_arguments(file_env: FlowEnv) -> None:
    missing = file_env.client.get("/api/v1/files/work/a.jpg")
    assert missing.status_code == 400 and missing.json()["code"] == 40001

    bad_expires = file_env.client.get(
        "/api/v1/files/work/a.jpg", params={"expires": "not-int", "signature": "abc"}
    )
    assert bad_expires.status_code == 400 and bad_expires.json()["code"] == 40001

    unknown_bucket = file_env.client.get(
        "/api/v1/files/public/a.jpg",
        params={"expires": "9999999999", "signature": "abc"},
    )
    assert unknown_bucket.status_code == 404 and unknown_bucket.json()["code"] == 40401

    flat_key = file_env.client.get(
        "/api/v1/files/work/photo.jpg",
        params={"expires": "9999999999", "signature": "abc"},
    )
    assert flat_key.status_code == 404 and flat_key.json()["code"] == 40401


def test_signed_file_returns_not_found_for_missing_object(file_env: FlowEnv) -> None:
    url = file_env.storage.signed_url("2026/missing.jpg", ttl_seconds=60)
    path, params = _signed_parts(url)
    response = file_env.client.get(path, params=params)
    assert response.status_code == 404 and response.json()["code"] == 40401


def test_signed_file_rejects_path_traversal(file_env: FlowEnv) -> None:
    response = file_env.client.get(
        "/api/v1/files/work/../secret.jpg",
        params={"expires": "9999999999", "signature": "abc"},
    )
    assert response.status_code == 404 and response.json()["code"] == 40401
