"""独立模型推理服务（P2-22 / P3-26）：FastAPI ``/infer`` + 健康检查。

契约（与后端 ``app.services.inference.HttpInferenceClient`` 对齐）：
- 请求：``POST /infer``，Header ``X-Internal-Token``（配置后必填），Body
  ``{"work_id", "images": [{image_id, url, is_primary, sha256?}], "vl_image_limit", "tasks"}``；
- 响应：``{"prediction": {...}}``，字段与后端 ``parse_prediction`` 兼容；
- 仅主图参与模型推理，图片只从受允许的内部主机获取（fail-closed，禁止任意外网 URL SSRF）；
- 权重未配置/校验失败时 ``/health/ready`` 503 且 ``/infer`` 503，不返回伪造预测。
"""

from __future__ import annotations

import asyncio
import hmac
import os
import re
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image  # noqa: F401 - 供类型标注与图片解码依赖显式声明
from pydantic import BaseModel, ConfigDict, Field

from model.inference.backend import ModelBackend, ModelNotReadyError, build_backend
from model.utils.image import ImageDecodeError, decode_image_bytes, sha256_bytes
from model.utils.weights import WeightIntegrityError


@dataclass
class InferenceSettings:
    weights_dir: str = "models"
    backend: str = "auto"
    api_token: str | None = None
    allowed_hosts: tuple[str, ...] = ()
    max_image_bytes: int = 1024 * 1024
    fetch_timeout_seconds: float = 10.0
    inference_timeout_seconds: float = 15.0
    device: str = "cpu"
    gradcam_dir: str | None = None
    public_base_url: str | None = None
    ca_bundle: str | None = None
    service_name: str = "heritagelink-model-inference"
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> InferenceSettings:
        env = os.environ if environ is None else environ
        hosts = tuple(
            host.strip().lower()
            for host in env.get("INFERENCE_ALLOWED_HOSTS", "").split(",")
            if host.strip()
        )
        token = env.get("INFERENCE_API_TOKEN") or None
        return cls(
            weights_dir=env.get("INFERENCE_WEIGHTS_DIR") or "models",
            backend=env.get("INFERENCE_BACKEND", "auto"),
            api_token=token,
            allowed_hosts=hosts,
            max_image_bytes=int(env.get("INFERENCE_MAX_IMAGE_BYTES", str(1024 * 1024))),
            fetch_timeout_seconds=float(
                env.get("INFERENCE_FETCH_TIMEOUT_SECONDS", "10")
            ),
            inference_timeout_seconds=float(env.get("INFERENCE_TIMEOUT_SECONDS", "15")),
            device=env.get("INFERENCE_DEVICE", "cpu"),
            gradcam_dir=env.get("INFERENCE_GRADCAM_DIR") or None,
            public_base_url=(env.get("INFERENCE_PUBLIC_BASE_URL") or "").strip() or None,
            ca_bundle=(env.get("INFERENCE_CA_BUNDLE") or "").strip() or None,
        )


class ImageFetchError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class HttpImageFetcher:
    """只访问配置白名单主机的图片获取器；禁止重定向、凭据与超限响应。"""

    def __init__(
        self,
        *,
        allowed_hosts: tuple[str, ...],
        timeout_seconds: float,
        max_bytes: int,
        ca_bundle: str | None = None,
    ) -> None:
        self._allowed_hosts = {host.lower() for host in allowed_hosts}
        self._timeout = timeout_seconds
        self._max_bytes = max_bytes
        self._verify: bool | str = ca_bundle or True

    async def __call__(self, url: str) -> bytes:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ImageFetchError(
                400, "INVALID_IMAGE_URL", "仅支持 http/https 图片地址"
            )
        if parsed.username or parsed.password:
            raise ImageFetchError(400, "INVALID_IMAGE_URL", "图片地址不得携带凭据")
        if not self._allowed_hosts:
            raise ImageFetchError(
                400, "IMAGE_SOURCE_NOT_ALLOWED", "推理服务未配置允许的图片主机"
            )
        if parsed.hostname.lower() not in self._allowed_hosts:
            raise ImageFetchError(
                400, "IMAGE_SOURCE_NOT_ALLOWED", "图片主机不在允许列表内"
            )
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, follow_redirects=False, verify=self._verify
            ) as client, client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise ImageFetchError(400, "IMAGE_FETCH_FAILED", "图片获取失败")
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > self._max_bytes:
                        raise ImageFetchError(
                            413, "IMAGE_TOO_LARGE", "图片大小超过限制"
                        )
                    chunks.append(chunk)
                return b"".join(chunks)
        except ImageFetchError:
            raise
        except httpx.HTTPError as exc:
            raise ImageFetchError(502, "IMAGE_FETCH_FAILED", "图片获取失败") from exc


class ImageRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_id: int = Field(ge=1)
    url: str = Field(min_length=1, max_length=2000)
    is_primary: bool = False
    sha256: str | None = Field(default=None, min_length=64, max_length=64)


class InferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_id: int = Field(ge=1)
    images: list[ImageRef] = Field(min_length=1, max_length=9)
    vl_image_limit: int = Field(default=1, ge=1, le=9)
    tasks: list[str] | None = None


ImageFetcher = Callable[[str], Awaitable[bytes]]


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content={"error": {"code": code, "message": message}}
    )


def _select_primary(images: list[ImageRef]) -> ImageRef:
    for image in images:
        if image.is_primary:
            return image
    return images[0]


def _build_prediction_payload(
    result: dict[str, Any], *, backend_name: str, elapsed: float
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "craft_type": result["craft_type"],
        "craft_confidence": float(result["craft_confidence"]),
        "sub_type": result.get("sub_type"),
        "sub_confidence": result.get("sub_confidence"),
        "style_tags": list(result.get("style_tags") or []),
        "complexity_score": result.get("complexity_score"),
        "complexity_components": dict(result.get("complexity_components") or {}),
        "quality_score": result.get("quality_score"),
        "grad_cam_urls": list(result.get("grad_cam_urls") or []),
        "style_description": result.get("style_description"),
        "visible_details": list(result.get("visible_details") or []),
        "model_versions": {
            **(result.get("model_versions") or {}),
            "inference_backend": backend_name,
        },
        "inference_time": round(max(elapsed, 0.0), 4),
        "analysis_version": str(result.get("analysis_version") or "analysis-v1"),
        "degraded": bool(result.get("degraded", False)),
        "degradation_reasons": [
            str(item) for item in (result.get("degradation_reasons") or [])
        ],
    }
    vector = result.get("style_vector")
    embedding_model = result.get("style_embedding_model")
    embedding_version = result.get("style_embedding_version")
    if vector is not None and embedding_model and embedding_version:
        payload["style_vector"] = [float(value) for value in vector]
        payload["style_embedding_model"] = str(embedding_model)
        payload["style_embedding_version"] = str(embedding_version)
    return payload


_GRADCAM_NAME = re.compile(r"^[0-9a-f]{32}\.png$")
_GRADCAM_MAX_AGE_SECONDS = 24 * 3600


def _resolved_gradcam_dir(settings: InferenceSettings) -> Path:
    if settings.gradcam_dir:
        return Path(settings.gradcam_dir)
    return Path(tempfile.gettempdir()) / "heritagelink-gradcam"


def _persist_gradcam_artifact(
    result: dict[str, Any], settings: InferenceSettings
) -> dict[str, Any]:
    """将后端返回的 Grad-CAM PNG 落盘为不可猜测文件名，并填入可读取的 URL。

    ``result`` 可能来自真实后端（含 ``grad_cam_png`` 字节）或测试替身；没有 PNG 时原样返回。
    返回的新字典不包含私有字段 ``grad_cam_png``，避免大字节进入 JSON 响应。
    """

    payload = dict(result)
    png = payload.pop("grad_cam_png", None)
    if not isinstance(png, (bytes, bytearray)) or not png:
        return payload
    directory = _resolved_gradcam_dir(settings)
    directory.mkdir(parents=True, exist_ok=True)
    now = time.time()
    try:
        for existing in directory.glob("*.png"):
            if now - existing.stat().st_mtime > _GRADCAM_MAX_AGE_SECONDS:
                existing.unlink(missing_ok=True)
    except OSError:
        pass
    name = f"{uuid.uuid4().hex}.png"
    target = directory / name
    temporary = target.with_suffix(".tmp")
    temporary.write_bytes(bytes(png))
    temporary.replace(target)
    base = (settings.public_base_url or "").rstrip("/")
    payload["grad_cam_urls"] = [f"{base}/artifacts/gradcam/{name}"]
    return payload


def create_app(
    settings: InferenceSettings | None = None,
    *,
    backend: ModelBackend | None = None,
    image_fetcher: ImageFetcher | None = None,
) -> FastAPI:
    resolved = settings or InferenceSettings.from_env()
    app = FastAPI(title="HeritageLink Model Inference", version="0.1.0")
    app.state.settings = resolved
    resolved_backend = backend
    backend_error: str | None = None
    if resolved_backend is None:
        try:
            resolved_backend = build_backend(
                resolved.backend, resolved.weights_dir, device=resolved.device
            )
        except (ModelNotReadyError, WeightIntegrityError, OSError, ValueError) as exc:
            backend_error = str(exc)
    app.state.backend = resolved_backend
    app.state.backend_error = backend_error
    fetcher: ImageFetcher = image_fetcher or HttpImageFetcher(
        allowed_hosts=resolved.allowed_hosts,
        timeout_seconds=resolved.fetch_timeout_seconds,
        max_bytes=resolved.max_image_bytes,
        ca_bundle=resolved.ca_bundle,
    )

    class _Unauthorized(Exception):
        pass

    async def require_token(
        x_internal_token: str | None = Header(default=None, alias="X-Internal-Token")
    ) -> None:
        if resolved.api_token and (
            not x_internal_token
            or not hmac.compare_digest(x_internal_token, resolved.api_token)
        ):
            raise _Unauthorized()

    @app.exception_handler(_Unauthorized)
    async def _unauthorized_handler(
        _request: Request, _exc: _Unauthorized
    ) -> JSONResponse:
        return _error_response(401, "UNAUTHORIZED", "内部推理令牌无效")

    @app.get("/health/live")
    async def health_live() -> dict[str, Any]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def health_ready() -> JSONResponse:
        if resolved_backend is None:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "unavailable",
                    "checks": {"model": backend_error or "not_ready"},
                },
            )
        ready, reason = resolved_backend.readiness()
        if not ready:
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable", "checks": {"model": reason}},
            )
        return JSONResponse(
            status_code=200,
            content={
                "status": "ready",
                "checks": {"model": "ok"},
                "model_version": resolved_backend.model_version,
            },
        )

    @app.post("/infer", dependencies=[Depends(require_token)])
    async def infer(payload: InferRequest) -> JSONResponse:
        if resolved_backend is None:
            return _error_response(
                503, "MODEL_NOT_READY", backend_error or "模型权重未就绪"
            )
        is_ready, unready_reason = resolved_backend.readiness()
        if not is_ready:
            return _error_response(
                503, "MODEL_NOT_READY", unready_reason or "模型未就绪"
            )
        primary = _select_primary(payload.images)
        try:
            raw = await fetcher(primary.url)
        except ImageFetchError as exc:
            return _error_response(exc.status_code, exc.code, exc.message)
        if len(raw) > resolved.max_image_bytes:
            return _error_response(413, "IMAGE_TOO_LARGE", "图片大小超过限制")
        if primary.sha256 and sha256_bytes(raw).lower() != primary.sha256.lower():
            return _error_response(400, "IMAGE_HASH_MISMATCH", "图片校验值与内容不一致")
        try:
            image = decode_image_bytes(raw)
        except ImageDecodeError as exc:
            return _error_response(400, "INVALID_IMAGE", str(exc))

        started = time.perf_counter()
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(resolved_backend.predict, image),
                timeout=resolved.inference_timeout_seconds,
            )
        except TimeoutError:
            return _error_response(504, "MODEL_TIMEOUT", "模型推理超时")
        except Exception as exc:  # noqa: BLE001 - 不阻断主流程，按约定降级或记录
            return _error_response(
                503, "MODEL_INFERENCE_FAILED", f"模型推理失败：{type(exc).__name__}"
            )
        elapsed = time.perf_counter() - started
        result = await asyncio.to_thread(_persist_gradcam_artifact, result, resolved)
        prediction = _build_prediction_payload(
            result, backend_name=resolved.backend, elapsed=elapsed
        )
        return JSONResponse(
            status_code=200,
            content={"prediction": prediction, "work_id": payload.work_id},
        )

    @app.get("/artifacts/gradcam/{name}")
    async def get_gradcam_artifact(name: str) -> Response:
        """提供本服务生成的 Grad-CAM 热力图（随机文件名即能力凭据，仅允许 PNG）。"""

        if not _GRADCAM_NAME.match(name):
            return JSONResponse(
                status_code=404,
                content={"error": {"code": "NOT_FOUND", "message": "资源不存在"}},
            )
        path = _resolved_gradcam_dir(resolved) / name
        try:
            content = await asyncio.to_thread(path.read_bytes)
        except OSError:
            return JSONResponse(
                status_code=404,
                content={"error": {"code": "NOT_FOUND", "message": "资源不存在"}},
            )
        return Response(
            content=content,
            media_type="image/png",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, max-age=3600",
            },
        )

    return app
