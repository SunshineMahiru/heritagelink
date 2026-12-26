"""推理服务 Grad-CAM 资产回传与对象存储签名测试（IL657P 后端侧）。"""

from __future__ import annotations

import asyncio

import httpx

from app.services.agent import WorkAnalysisRecord, serialize_work_analysis
from app.services.inference import HttpInferenceClient, InferencePrediction, persist_grad_cam_images
from app.storage.objects import LocalObjectStorage

PNG = b"\x89PNG\r\n\x1a\n" + b"gradcam-bytes"


def test_http_inference_client_downloads_gradcam_png_and_marks_failure_degraded() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/infer":
            return httpx.Response(
                200,
                json={
                    "prediction": {
                        "craft_type": "ceramic",
                        "craft_confidence": 0.9,
                        "sub_type": "blue_and_white",
                        "sub_confidence": 0.8,
                        "style_tags": [],
                        "style_vector": None,
                        "complexity_score": 55.0,
                        "complexity_components": {"formula_version": "complexity-v1"},
                        "grad_cam_urls": ["/artifacts/gradcam/abc.png"],
                        "visible_details": [],
                        "model_versions": {"image_model": "m-v1"},
                        "inference_time": 0.1,
                        "analysis_version": "analysis-v1",
                        "degraded": True,
                        "degradation_reasons": ["STYLE_MODEL_NOT_READY"],
                    }
                },
            )
        if request.url.path == "/artifacts/gradcam/abc.png":
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        return httpx.Response(404)

    client = HttpInferenceClient(
        base_url="http://model-inference:8000",
        internal_token="tok",
        transport=httpx.MockTransport(handler),
    )

    async def scenario() -> InferencePrediction:
        return await client.predict(
            work_id=1,
            images=[{"image_id": 1, "url": "http://backend/a.jpg", "is_primary": True}],
        )

    prediction = asyncio.run(scenario())
    assert prediction.grad_cam_images == [PNG]
    assert prediction.grad_cam_urls == []  # 内部地址不直接暴露给前端
    assert prediction.degraded is True
    assert prediction.degradation_reasons == ["STYLE_MODEL_NOT_READY"]

    def failing_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/infer":
            return httpx.Response(
                200,
                json={
                    "prediction": {
                        "craft_type": "ceramic",
                        "craft_confidence": 0.9,
                        "sub_type": "blue_and_white",
                        "sub_confidence": 0.8,
                        "grad_cam_urls": ["/artifacts/gradcam/missing.png"],
                        "degraded": False,
                        "degradation_reasons": [],
                    }
                },
            )
        return httpx.Response(500)

    failing_client = HttpInferenceClient(
        base_url="http://model-inference:8000",
        transport=httpx.MockTransport(failing_handler),
    )
    failed = asyncio.run(
        failing_client.predict(
            work_id=1,
            images=[{"image_id": 1, "url": "http://backend/a.jpg", "is_primary": True}],
        )
    )
    assert failed.grad_cam_images == [] and failed.grad_cam_urls == []
    assert failed.degraded is True and "GRADCAM_UNAVAILABLE" in failed.degradation_reasons


def test_persist_gradcam_to_object_storage_and_serialize_signed_url(tmp_path) -> None:
    storage = LocalObjectStorage(
        tmp_path / "uploads",
        secret="test-secret",
        public_base_url="http://testserver",
    )

    async def scenario() -> list[str]:
        urls, failed = await persist_grad_cam_images(storage, work_id=7, images=[PNG])
        assert failed is False
        return urls

    urls = asyncio.run(scenario())
    assert len(urls) == 1 and urls[0].startswith("/api/v1/files/derived/gradcam/work-7-")
    key = urls[0].removeprefix("/api/v1/files/")
    bucket, object_key = key.split("/", 1)
    assert bucket == "derived"
    assert asyncio.run(storage.get(object_key, bucket="derived")) == PNG

    record = WorkAnalysisRecord(
        id=1,
        work_id=7,
        task_id=1,
        analysis_version="analysis-v1",
        craft_type_pred="ceramic",
        craft_confidence=0.9,
        sub_type_pred="blue_and_white",
        sub_confidence=0.8,
        grad_cam_urls=urls,
    )
    unsigned = serialize_work_analysis(record)
    assert unsigned["grad_cam_urls"] == urls
    signed = serialize_work_analysis(record, storage.sign_stored_url)
    signed_url = signed["grad_cam_urls"][0]
    assert signed_url.startswith("http://testserver/api/v1/files/derived/gradcam/")
    assert "signature=" in signed_url and "expires=" in signed_url
