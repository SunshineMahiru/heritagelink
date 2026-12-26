"""独立推理服务测试（P2-22 / P3-26）：鉴权、健康检查、契约字段、图片校验、超时与错误映射。"""

from __future__ import annotations

import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.services.inference import InferenceError, InferencePrediction, parse_prediction
from model.inference.app import (
    HttpImageFetcher,
    ImageFetchError,
    InferenceSettings,
    create_app,
)
from model.scripts.make_smoke_dataset import _draw_synthetic


class StubBackend:
    model_version = "stub-v1"

    def __init__(self, *, ready: bool = True, result: dict | None = None) -> None:
        self.ready = ready
        self.calls: list[tuple[int, int]] = []
        self.result = result or {
            "craft_type": "ceramic",
            "craft_confidence": 0.91,
            "sub_type": "blue_and_white",
            "sub_confidence": 0.88,
            "style_tags": [{"code": "traditional_pattern", "confidence": 0.77}],
            "style_vector": None,
            "style_embedding_model": None,
            "style_embedding_version": None,
            "complexity_score": 62.5,
            "complexity_components": {"rule": "complexity-v1"},
            "quality_score": None,
            "grad_cam_urls": [],
            "style_description": None,
            "visible_details": [],
            "model_versions": {"image_model": "stub-v1"},
            "analysis_version": "analysis-v1",
            "degraded": False,
            "degradation_reasons": [],
        }

    def readiness(self) -> tuple[bool, str]:
        return (True, "ok") if self.ready else (False, "weights_missing")

    def predict(self, image: Image.Image) -> dict:
        self.calls.append((image.size[0], image.size[1]))
        return dict(self.result)


def _jpeg(size: int = 320) -> bytes:
    image = _draw_synthetic(("ceramic", "blue_and_white"), 11, size=size)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=88)
    return buffer.getvalue()


def _client(
    *,
    backend=None,
    fetcher=None,
    token: str | None = "secret-token",
    timeout: float = 5.0,
    max_bytes: int = 1024 * 1024,
):
    settings = InferenceSettings(
        weights_dir="unused",
        backend="stub",
        api_token=token,
        allowed_hosts=("backend",),
        inference_timeout_seconds=timeout,
        max_image_bytes=max_bytes,
    )
    fetched: list[str] = []

    async def default_fetcher(url: str) -> bytes:
        fetched.append(url)
        return _jpeg()

    app = create_app(
        settings,
        backend=backend or StubBackend(),
        image_fetcher=fetcher or default_fetcher,
    )
    return TestClient(app), fetched


def _payload(**overrides) -> dict:
    payload = {
        "work_id": 12,
        "images": [
            {
                "image_id": 1,
                "url": "http://backend/api/v1/files/work/a/primary.jpg",
                "is_primary": True,
            },
            {
                "image_id": 2,
                "url": "http://backend/api/v1/files/work/a/secondary.jpg",
                "is_primary": False,
            },
        ],
        "vl_image_limit": 1,
        "tasks": ["classify", "style", "complexity", "grad_cam"],
    }
    payload.update(overrides)
    return payload


def test_health_and_token_authentication() -> None:
    backend = StubBackend()
    client, _ = _client(backend=backend, token="secret-token")
    try:
        assert client.get("/health/live").status_code == 200
        ready = client.get("/health/ready")
        assert ready.status_code == 200 and ready.json()["status"] == "ready"
        assert ready.json()["model_version"] == "stub-v1"

        missing = client.post("/infer", json=_payload())
        assert (
            missing.status_code == 401
            and missing.json()["error"]["code"] == "UNAUTHORIZED"
        )
        wrong = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "wrong"}
        )
        assert wrong.status_code == 401
        ok = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert ok.status_code == 200
        assert backend.calls == [(320, 320)]
    finally:
        client.close()


def test_token_optional_when_not_configured() -> None:
    client, _ = _client(token=None)
    try:
        response = client.post("/infer", json=_payload())
        assert response.status_code == 200
    finally:
        client.close()


def test_infer_response_matches_backend_contract() -> None:
    client, fetched = _client()
    try:
        response = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["work_id"] == 12 and "prediction" in body
        prediction = parse_prediction(body["prediction"])
        assert isinstance(prediction, InferencePrediction)
        assert (
            prediction.craft_type == "ceramic"
            and prediction.sub_type == "blue_and_white"
        )
        assert prediction.craft_confidence == 0.91 and prediction.sub_confidence == 0.88
        assert prediction.style_tags == [
            {"code": "traditional_pattern", "confidence": 0.77}
        ]
        assert prediction.complexity_score == 62.5
        assert prediction.inference_time >= 0
        assert prediction.model_versions["image_model"] == "stub-v1"
        assert prediction.model_versions["inference_backend"] == "stub"
        assert prediction.degraded is False and prediction.degradation_reasons == []
        # 只获取主图，不拉取非主图
        assert fetched == ["http://backend/api/v1/files/work/a/primary.jpg"]
    finally:
        client.close()


def test_infer_without_primary_flag_uses_first_image() -> None:
    client, fetched = _client()
    try:
        payload = _payload(
            images=[
                {"image_id": 1, "url": "http://backend/first.jpg"},
                {"image_id": 2, "url": "http://backend/second.jpg"},
            ]
        )
        response = client.post(
            "/infer", json=payload, headers={"X-Internal-Token": "secret-token"}
        )
        assert response.status_code == 200
        assert fetched == ["http://backend/first.jpg"]
    finally:
        client.close()


def test_infer_validation_errors() -> None:
    client, fetched = _client()
    headers = {"X-Internal-Token": "secret-token"}
    try:
        invalid_payloads = [
            {"work_id": 0, "images": _payload()["images"]},
            {"work_id": 1, "images": []},
            {"work_id": 1, "images": _payload()["images"] * 5},
            {"work_id": 1, "images": [{"image_id": 0, "url": "http://backend/a.jpg"}]},
            {
                "work_id": 1,
                "images": [{"image_id": 1, "url": "http://backend/a.jpg", "extra": 1}],
            },
            {"work_id": 1, "images": _payload()["images"], "vl_image_limit": 0},
            {"work_id": 1, "images": _payload()["images"], "unknown": True},
        ]
        for payload in invalid_payloads:
            response = client.post("/infer", json=payload, headers=headers)
            assert response.status_code == 422, payload
        assert fetched == []
    finally:
        client.close()


def test_infer_image_errors_and_sha_verification() -> None:
    good = _jpeg()

    async def fetcher(url: str) -> bytes:
        if url.endswith("broken.jpg"):
            return b"broken"
        if url.endswith("big.jpg"):
            return b"x" * 300_000
        return good

    client, _ = _client(fetcher=fetcher, max_bytes=200_000, token="secret-token")
    headers = {"X-Internal-Token": "secret-token"}
    try:
        broken = client.post(
            "/infer",
            json=_payload(
                images=[
                    {
                        "image_id": 1,
                        "url": "http://backend/broken.jpg",
                        "is_primary": True,
                    }
                ]
            ),
            headers=headers,
        )
        assert (
            broken.status_code == 400
            and broken.json()["error"]["code"] == "INVALID_IMAGE"
        )

        too_large = client.post(
            "/infer",
            json=_payload(
                images=[
                    {"image_id": 1, "url": "http://backend/big.jpg", "is_primary": True}
                ]
            ),
            headers=headers,
        )
        assert (
            too_large.status_code == 413
            and too_large.json()["error"]["code"] == "IMAGE_TOO_LARGE"
        )

        bad_hash = client.post(
            "/infer",
            json=_payload(
                images=[
                    {
                        "image_id": 1,
                        "url": "http://backend/a.jpg",
                        "is_primary": True,
                        "sha256": "0" * 64,
                    }
                ]
            ),
            headers=headers,
        )
        assert (
            bad_hash.status_code == 400
            and bad_hash.json()["error"]["code"] == "IMAGE_HASH_MISMATCH"
        )

        import hashlib

        digest = hashlib.sha256(good).hexdigest()
        matched = client.post(
            "/infer",
            json=_payload(
                images=[
                    {
                        "image_id": 1,
                        "url": "http://backend/a.jpg",
                        "is_primary": True,
                        "sha256": digest,
                    }
                ]
            ),
            headers=headers,
        )
        assert matched.status_code == 200
    finally:
        client.close()


def test_infer_maps_fetch_errors_and_model_unready() -> None:
    async def rejecting_fetcher(url: str) -> bytes:
        raise ImageFetchError(400, "IMAGE_SOURCE_NOT_ALLOWED", "图片主机不在允许列表内")

    client, _ = _client(fetcher=rejecting_fetcher)
    try:
        response = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert (
            response.status_code == 400
            and response.json()["error"]["code"] == "IMAGE_SOURCE_NOT_ALLOWED"
        )
    finally:
        client.close()

    unready_client, _ = _client(backend=StubBackend(ready=False))
    try:
        ready = unready_client.get("/health/ready")
        assert (
            ready.status_code == 503
            and ready.json()["checks"]["model"] == "weights_missing"
        )
        infer = unready_client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert (
            infer.status_code == 503
            and infer.json()["error"]["code"] == "MODEL_NOT_READY"
        )
    finally:
        unready_client.close()

    app = create_app(
        InferenceSettings(weights_dir="definitely-missing-dir", backend="auto"),
        image_fetcher=None,
    )
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 503
        infer = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert (
            infer.status_code == 503
            and infer.json()["error"]["code"] == "MODEL_NOT_READY"
        )


def test_explicit_backend_with_missing_weights_stays_not_ready(tmp_path) -> None:
    app = create_app(
        InferenceSettings(
            weights_dir=str(tmp_path / "missing-weights"),
            backend="hog_svm",
        ),
        image_fetcher=None,
    )
    with TestClient(app) as client:
        ready = client.get("/health/ready")
        assert ready.status_code == 503
        assert ready.json()["checks"]["model"] != "ok"
        infer = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert (
            infer.status_code == 503
            and infer.json()["error"]["code"] == "MODEL_NOT_READY"
        )


def test_infer_timeout_maps_to_504() -> None:
    class SlowBackend(StubBackend):
        def predict(self, image: Image.Image) -> dict:
            time.sleep(0.25)
            return super().predict(image)

    client, _ = _client(backend=SlowBackend(), timeout=0.05)
    try:
        response = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert (
            response.status_code == 504
            and response.json()["error"]["code"] == "MODEL_TIMEOUT"
        )
    finally:
        client.close()


def test_http_fetcher_ssrf_guards() -> None:
    fetcher = HttpImageFetcher(
        allowed_hosts=("backend",), timeout_seconds=1, max_bytes=1024
    )
    import asyncio

    for url, code in (
        ("file:///etc/passwd", "INVALID_IMAGE_URL"),
        ("http://user:pass@backend/a.jpg", "INVALID_IMAGE_URL"),
        ("http://evil.example/a.jpg", "IMAGE_SOURCE_NOT_ALLOWED"),
    ):
        with pytest.raises(ImageFetchError) as exc_info:
            asyncio.run(fetcher(url))
        assert exc_info.value.code == code

    empty = HttpImageFetcher(allowed_hosts=(), timeout_seconds=1, max_bytes=1024)
    with pytest.raises(ImageFetchError) as exc_info:
        asyncio.run(empty("http://backend/a.jpg"))
    assert (
        exc_info.value.code == "IMAGE_SOURCE_NOT_ALLOWED"
        and exc_info.value.status_code == 400
    )


def test_inference_settings_from_env() -> None:
    settings = InferenceSettings.from_env(
        {
            "INFERENCE_WEIGHTS_DIR": "/models",
            "INFERENCE_BACKEND": "onnx",
            "INFERENCE_API_TOKEN": "token",
            "INFERENCE_ALLOWED_HOSTS": "backend, minio ,model-inference",
            "INFERENCE_TIMEOUT_SECONDS": "8",
        }
    )
    assert settings.weights_dir == "/models" and settings.backend == "onnx"
    assert settings.api_token == "token"
    assert settings.allowed_hosts == ("backend", "minio", "model-inference")
    assert settings.inference_timeout_seconds == 8.0
    assert InferenceSettings.from_env({}).api_token is None


def test_backend_error_types_are_strings() -> None:
    error = InferenceError("MODEL_TIMEOUT", "模型推理超时", retryable=True)
    assert error.code == "MODEL_TIMEOUT" and error.retryable is True


def test_gradcam_artifact_persisted_served_and_degrades_preserved(tmp_path) -> None:
    """IL657P：Grad-CAM PNG 落盘为随机文件名并可通过 /artifacts/gradcam 读取，降级原因保留。"""

    png = b"\x89PNG\r\n\x1a\n" + b"fake-gradcam-overlay"

    class GradcamStub(StubBackend):
        def predict(self, image: Image.Image) -> dict:
            result = super().predict(image)
            result["grad_cam_png"] = png
            result["style_tags"] = []
            result["degraded"] = True
            result["degradation_reasons"] = ["STYLE_MODEL_NOT_READY", "STYLE_VECTOR_NOT_READY"]
            return result

    settings = InferenceSettings(
        weights_dir="unused",
        backend="stub",
        api_token="secret-token",
        allowed_hosts=("backend",),
        gradcam_dir=str(tmp_path / "gradcam"),
        public_base_url="http://127.0.0.1:18100/",
    )
    async def fetcher(url: str) -> bytes:
        return _jpeg()

    app = create_app(settings, backend=GradcamStub(), image_fetcher=fetcher)
    with TestClient(app) as client:
        response = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert response.status_code == 200, response.text
        prediction = response.json()["prediction"]
        assert "grad_cam_png" not in prediction
        url = prediction["grad_cam_urls"][0]
        assert url.startswith("http://127.0.0.1:18100/artifacts/gradcam/")
        assert url.endswith(".png")
        assert prediction["degraded"] is True
        assert prediction["degradation_reasons"] == ["STYLE_MODEL_NOT_READY", "STYLE_VECTOR_NOT_READY"]

        served = client.get("/artifacts/gradcam/" + url.rsplit("/", 1)[-1])
        assert served.status_code == 200
        assert served.headers["content-type"].startswith("image/png")
        assert served.content == png
        assert client.get("/artifacts/gradcam/not-a-token.png").status_code == 404
        assert client.get("/artifacts/gradcam/" + "0" * 32 + ".png").status_code == 404


def test_gradcam_artifact_persisted_served_and_degrades_preserved(tmp_path) -> None:
    """IL657P：Grad-CAM PNG 落盘为随机文件名并可通过 /artifacts/gradcam 读取，降级原因保留。"""

    png = b"\x89PNG\r\n\x1a\n" + b"fake-gradcam-overlay"

    class GradcamStub(StubBackend):
        def predict(self, image: Image.Image) -> dict:
            result = super().predict(image)
            result["grad_cam_png"] = png
            result["style_tags"] = []
            result["degraded"] = True
            result["degradation_reasons"] = ["STYLE_MODEL_NOT_READY", "STYLE_VECTOR_NOT_READY"]
            return result

    settings = InferenceSettings(
        weights_dir="unused",
        backend="stub",
        api_token="secret-token",
        allowed_hosts=("backend",),
        gradcam_dir=str(tmp_path / "gradcam"),
        public_base_url="http://127.0.0.1:18100/",
    )
    async def fetcher(url: str) -> bytes:
        return _jpeg()

    app = create_app(settings, backend=GradcamStub(), image_fetcher=fetcher)
    with TestClient(app) as client:
        response = client.post(
            "/infer", json=_payload(), headers={"X-Internal-Token": "secret-token"}
        )
        assert response.status_code == 200, response.text
        prediction = response.json()["prediction"]
        assert "grad_cam_png" not in prediction
        url = prediction["grad_cam_urls"][0]
        assert url.startswith("http://127.0.0.1:18100/artifacts/gradcam/")
        assert url.endswith(".png")
        assert prediction["degraded"] is True
        assert prediction["degradation_reasons"] == ["STYLE_MODEL_NOT_READY", "STYLE_VECTOR_NOT_READY"]

        served = client.get("/artifacts/gradcam/" + url.rsplit("/", 1)[-1])
        assert served.status_code == 200
        assert served.headers["content-type"].startswith("image/png")
        assert served.content == png
        assert client.get("/artifacts/gradcam/not-a-token.png").status_code == 404
        assert client.get("/artifacts/gradcam/" + "0" * 32 + ".png").status_code == 404
