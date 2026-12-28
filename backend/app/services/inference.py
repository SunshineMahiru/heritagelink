"""内部模型推理服务客户端（P3-26）。

Worker / 智能体只向内部推理服务 POST 短期签名图片地址，服务只返回结构化预测，
不接触业务数据库；请求超时与临时不可用标记为可重试，参数/图片错误不可重试。
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.schemas.works import CRAFT_SUB_TYPES, STYLE_TAGS


class InferenceError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class InferencePrediction:
    craft_type: str
    craft_confidence: float
    sub_type: str | None = None
    sub_confidence: float | None = None
    style_tags: list[dict[str, Any]] = field(default_factory=list)
    style_vector: list[float] | None = None
    style_embedding_model: str | None = None
    style_embedding_version: str | None = None
    complexity_score: float | None = None
    complexity_components: dict[str, Any] = field(default_factory=dict)
    quality_score: float | None = None
    grad_cam_urls: list[str] = field(default_factory=list)
    style_description: str | None = None
    visible_details: list[str] = field(default_factory=list)
    model_versions: dict[str, Any] = field(default_factory=dict)
    inference_time: float = 0.0
    analysis_version: str = "analysis-v1"
    degraded: bool = False
    degradation_reasons: list[str] = field(default_factory=list)
    # 推理服务返回的 Grad-CAM PNG 字节；仅用于后端落盘到对象存储，不进入数据库或对外 JSON
    grad_cam_images: list[bytes] = field(default_factory=list, repr=False, compare=False)


def _finite_number(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InferenceError("INFERENCE_RESPONSE_INVALID", f"推理结果字段 {field_name} 必须为数字", retryable=True)
    result = float(value)
    if not math.isfinite(result):
        raise InferenceError("INFERENCE_RESPONSE_INVALID", f"推理结果字段 {field_name} 必须为有限数值", retryable=True)
    return result


def _confidence(value: Any, field_name: str) -> float:
    number = _finite_number(value, field_name)
    if not 0.0 <= number <= 1.0:
        raise InferenceError("INFERENCE_RESPONSE_INVALID", f"推理置信度 {field_name} 超出 0~1", retryable=True)
    return round(number, 4)


def parse_prediction(data: Any) -> InferencePrediction:
    if not isinstance(data, dict):
        raise InferenceError("INFERENCE_RESPONSE_INVALID", "推理服务返回格式不合法", retryable=True)
    craft_type = data.get("craft_type")
    if craft_type not in CRAFT_SUB_TYPES:
        raise InferenceError("INFERENCE_RESPONSE_INVALID", "推理工艺类别不在字典范围内", retryable=True)
    craft_confidence = _confidence(data.get("craft_confidence"), "craft_confidence")
    sub_type = data.get("sub_type")
    sub_confidence: float | None = None
    if sub_type is not None:
        if sub_type not in CRAFT_SUB_TYPES[craft_type]:
            raise InferenceError("INFERENCE_RESPONSE_INVALID", "推理子类不属于预测工艺", retryable=True)
        if data.get("sub_confidence") is None:
            raise InferenceError("INFERENCE_RESPONSE_INVALID", "子类预测缺少置信度", retryable=True)
        sub_confidence = _confidence(data.get("sub_confidence"), "sub_confidence")

    raw_tags = data.get("style_tags") or []
    if not isinstance(raw_tags, list):
        raise InferenceError("INFERENCE_RESPONSE_INVALID", "风格标签格式不合法", retryable=True)
    style_tags: list[dict[str, Any]] = []
    for item in raw_tags:
        if not isinstance(item, dict) or item.get("code") not in STYLE_TAGS[craft_type]:
            raise InferenceError("INFERENCE_RESPONSE_INVALID", "风格标签不在字典范围内", retryable=True)
        style_tags.append({"code": item["code"], "confidence": _confidence(item.get("confidence"), "style_tags")})

    vector = data.get("style_vector")
    style_vector: list[float] | None = None
    embedding_model = data.get("style_embedding_model")
    embedding_version = data.get("style_embedding_version")
    if vector is not None:
        if not isinstance(vector, list) or len(vector) != 512:
            raise InferenceError("INFERENCE_RESPONSE_INVALID", "风格向量维度必须为 512", retryable=True)
        style_vector = [_finite_number(value, "style_vector") for value in vector]
        if not isinstance(embedding_model, str) or not embedding_model.strip():
            raise InferenceError("INFERENCE_RESPONSE_INVALID", "风格向量缺少模型名称", retryable=True)
        if not isinstance(embedding_version, str) or not embedding_version.strip():
            raise InferenceError("INFERENCE_RESPONSE_INVALID", "风格向量缺少模型版本", retryable=True)
        embedding_model = embedding_model.strip()[:100]
        embedding_version = embedding_version.strip()[:50]
    else:
        embedding_model = None
        embedding_version = None

    complexity_score = data.get("complexity_score")
    if complexity_score is not None:
        complexity_score = _finite_number(complexity_score, "complexity_score")
        if not 0.0 <= complexity_score <= 100.0:
            raise InferenceError("INFERENCE_RESPONSE_INVALID", "复杂度评分超出 0~100", retryable=True)
    quality_score = data.get("quality_score")
    if quality_score is not None:
        quality_score = _finite_number(quality_score, "quality_score")
        if not 0.0 <= quality_score <= 100.0:
            raise InferenceError("INFERENCE_RESPONSE_INVALID", "质量评分超出 0~100", retryable=True)

    grad_cam_urls = data.get("grad_cam_urls") or []
    visible_details = data.get("visible_details") or []
    if not isinstance(grad_cam_urls, list) or not all(isinstance(item, str) for item in grad_cam_urls):
        raise InferenceError("INFERENCE_RESPONSE_INVALID", "Grad-CAM 地址格式不合法", retryable=True)
    if not isinstance(visible_details, list) or not all(isinstance(item, str) for item in visible_details):
        raise InferenceError("INFERENCE_RESPONSE_INVALID", "可见细节格式不合法", retryable=True)

    inference_time = _finite_number(data.get("inference_time", 0.0), "inference_time")
    if inference_time < 0:
        raise InferenceError("INFERENCE_RESPONSE_INVALID", "推理耗时不能为负数", retryable=True)
    model_versions = data.get("model_versions") if isinstance(data.get("model_versions"), dict) else {}
    description = data.get("style_description")
    return InferencePrediction(
        craft_type=craft_type,
        craft_confidence=craft_confidence,
        sub_type=sub_type,
        sub_confidence=sub_confidence,
        style_tags=style_tags,
        style_vector=style_vector,
        style_embedding_model=embedding_model,
        style_embedding_version=embedding_version,
        complexity_score=complexity_score,
        complexity_components=(
            data.get("complexity_components") if isinstance(data.get("complexity_components"), dict) else {}
        ),
        quality_score=quality_score,
        grad_cam_urls=list(grad_cam_urls),
        style_description=description if isinstance(description, str) else None,
        visible_details=list(visible_details),
        model_versions=dict(model_versions),
        inference_time=inference_time,
        analysis_version=str(data.get("analysis_version") or "analysis-v1")[:50],
        degraded=bool(data.get("degraded", False)),
        degradation_reasons=[str(item) for item in (data.get("degradation_reasons") or [])],
    )


class InferenceClient(Protocol):
    async def predict(
        self, *, work_id: int, images: list[dict[str, Any]], vl_image_limit: int = 1
    ) -> InferencePrediction: ...


def _response_error(response: httpx.Response) -> tuple[str | None, str | None]:
    """解析推理服务统一错误体 ``{"error": {"code", "message"}}``。"""

    try:
        body = response.json()
    except ValueError:
        return None, None
    if not isinstance(body, dict):
        return None, None
    error = body.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        message = error.get("message")
        return (str(code) if code else None, str(message) if message else None)
    code = body.get("code")
    message = body.get("message")
    return (str(code) if code else None, str(message) if message else None)


class HttpInferenceClient:
    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 25.0,
        internal_token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._token = internal_token
        self._transport = transport

    async def predict(
        self, *, work_id: int, images: list[dict[str, Any]], vl_image_limit: int = 1
    ) -> InferencePrediction:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["X-Internal-Token"] = self._token
        payload = {
            "work_id": work_id,
            "images": images,
            "vl_image_limit": vl_image_limit,
            "tasks": ["classify", "style", "complexity", "grad_cam"],
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
                response = await client.post(f"{self._base_url}/infer", headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise InferenceError("MODEL_TIMEOUT", "模型推理超时", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise InferenceError("MODEL_UNAVAILABLE", "模型推理服务暂不可用", retryable=True) from exc
        if response.status_code == 200:
            try:
                body = response.json()
            except ValueError as exc:
                raise InferenceError("INFERENCE_RESPONSE_INVALID", "推理服务返回非 JSON 内容", retryable=True) from exc
            if isinstance(body, dict) and isinstance(body.get("prediction"), dict):
                body = body["prediction"]
            prediction = parse_prediction(body)
            await self._attach_grad_cam_images(prediction)
            return prediction
        error_code, error_message = _response_error(response)
        if error_code == "MODEL_TIMEOUT" or response.status_code == 504:
            raise InferenceError("MODEL_TIMEOUT", error_message or "模型推理超时", retryable=True)
        if error_code == "MODEL_NOT_READY":
            raise InferenceError("MODEL_NOT_READY", error_message or "模型推理服务尚未就绪", retryable=True)
        if error_code == "IMAGE_SOURCE_NOT_ALLOWED":
            raise InferenceError(
                "IMAGE_SOURCE_NOT_ALLOWED",
                "图片地址来源不在模型服务允许列表内，请检查图片来源配置后重试",
                retryable=False,
            )
        if error_code == "IMAGE_FETCH_FAILED":
            raise InferenceError("IMAGE_FETCH_FAILED", "推理服务拉取作品图片失败", retryable=True)
        if error_code == "IMAGE_TOO_LARGE" or response.status_code == 413:
            raise InferenceError("IMAGE_TOO_LARGE", "作品图片大小超过推理服务限制", retryable=False)
        if response.status_code in {400, 422}:
            message = error_message or "推理服务拒绝图片输入"
            raise InferenceError("INVALID_IMAGE", message, retryable=False)
        if response.status_code in {408, 429} or response.status_code >= 500:
            raise InferenceError("MODEL_UNAVAILABLE", "模型推理服务暂时不可用", retryable=True)
        raise InferenceError("MODEL_UNAVAILABLE", f"模型推理服务返回异常状态 {response.status_code}", retryable=False)

    async def _attach_grad_cam_images(self, prediction: InferencePrediction) -> None:
        """拉取推理服务生成的 Grad-CAM 图片字节，供后端写入对象存储后再签发访问 URL。

        推理服务返回的热力图地址为内部地址（如 ``/artifacts/gradcam/<token>.png``），
        浏览器无法直接访问，因此由后端在同一内部网络内读取 PNG 并转存到自身对象存储。
        拉取失败时不再暴露内部地址，并按 Grad-CAM 不可用降级。
        """

        urls = [url for url in prediction.grad_cam_urls if isinstance(url, str)]
        if not urls:
            return
        base = self._base_url.rstrip("/")
        images: list[bytes] = []
        external: list[str] = []
        failed = False
        async with httpx.AsyncClient(timeout=min(self._timeout, 10.0), transport=self._transport) as client:
            for url in urls:
                if url.startswith("/"):
                    absolute = f"{base}{url}"
                elif url.startswith(base + "/"):
                    absolute = url
                else:
                    external.append(url)
                    continue
                try:
                    response = await client.get(absolute)
                except httpx.HTTPError:
                    failed = True
                    continue
                if response.status_code != 200 or not response.content.startswith(b"\x89PNG\r\n\x1a\n"):
                    failed = True
                    continue
                images.append(response.content)
        prediction.grad_cam_images = images
        prediction.grad_cam_urls = external
        if failed and not images:
            prediction.degraded = True
            if "GRADCAM_UNAVAILABLE" not in prediction.degradation_reasons:
                prediction.degradation_reasons.append("GRADCAM_UNAVAILABLE")


class MissingInferenceClient:
    """未配置内部推理服务地址时的占位客户端：明确失败，不生成伪造预测。"""

    async def predict(
        self, *, work_id: int, images: list[dict[str, Any]], vl_image_limit: int = 1
    ) -> InferencePrediction:
        del work_id, images, vl_image_limit
        raise InferenceError("INFERENCE_NOT_CONFIGURED", "模型推理服务尚未配置", retryable=False)


async def persist_grad_cam_images(storage: Any, work_id: int, images: list[bytes]) -> tuple[list[str], bool]:
    """把 Grad-CAM PNG 写入对象存储 ``derived`` 桶；返回规范路径列表与是否存在失败。"""

    if not images:
        return [], False
    urls: list[str] = []
    failed = False
    for index, content in enumerate(images):
        if not content or not content.startswith(b"\x89PNG\r\n\x1a\n"):
            failed = True
            continue
        digest = hashlib.sha256(content).hexdigest()[:16]
        key = f"gradcam/work-{work_id}-{digest}-{index}.png"
        try:
            await storage.put(key, content, "image/png", bucket="derived")
            urls.append(storage.canonical_url(key, bucket="derived"))
        except Exception:  # noqa: BLE001 - 存储失败按 Grad-CAM 降级，不阻断分析主流程
            failed = True
    return urls, failed
