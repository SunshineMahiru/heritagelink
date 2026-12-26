"""独立 BGE Embedding 服务（P2-11）：FastAPI ``/embed`` + 健康检查。

契约（与后端 ``app.services.embedding.HttpEmbedder`` 对齐）：
- 请求：``POST /embed``，Header ``X-Internal-Token``（配置后必填），Body
  ``{"texts": ["..."], "normalize": true}``；
- 响应：``{"model", "model_version", "dimension", "normalized", "embeddings": [[...]]}``；
- 模型默认 ``BAAI/bge-base-zh-v1.5``（中文语义检索，768 维）；模型未加载/加载失败时
  ``/health/ready`` 与 ``/embed`` 返回 503，不返回占位或伪造向量。
"""

from __future__ import annotations

import asyncio
import hmac
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


@dataclass
class EmbeddingSettings:
    model_name: str = "BAAI/bge-base-zh-v1.5"
    model_version: str = "bge-base-zh-v1.5"
    display_name: str | None = None
    device: str = "cpu"
    api_token: str | None = None
    expected_dimension: int = 768
    max_batch_size: int = 64
    max_text_chars: int = 4000
    service_name: str = "heritagelink-model-embedding"
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> EmbeddingSettings:
        env = os.environ if environ is None else environ
        token = env.get("EMBEDDING_API_TOKEN") or None
        return cls(
            model_name=env.get("EMBEDDING_MODEL") or "BAAI/bge-base-zh-v1.5",
            model_version=env.get("EMBEDDING_MODEL_VERSION") or "bge-base-zh-v1.5",
            display_name=env.get("EMBEDDING_MODEL_NAME") or None,
            device=env.get("EMBEDDING_DEVICE") or "cpu",
            api_token=token,
            expected_dimension=int(env.get("EMBEDDING_DIMENSION", "768")),
            max_batch_size=int(env.get("EMBEDDING_MAX_BATCH_SIZE", "64")),
            max_text_chars=int(env.get("EMBEDDING_MAX_TEXT_CHARS", "4000")),
        )


class SentenceTransformerEncoder:
    """基于 ``sentence-transformers`` 的 BGE 编码器；延迟加载，失败不伪造向量。"""

    def __init__(self, settings: EmbeddingSettings) -> None:
        self._settings = settings
        self._model: Any | None = None
        self._dimension: int | None = None
        self._error: str | None = None
        # 冷启动时 /health/ready 与 /embed 各自通过 asyncio.to_thread 触发懒加载；
        # 用进程内互斥锁保证并发冷请求只构建一次模型，其余线程等待并复用同一实例（IL660Z）。
        self._load_lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._settings.display_name or self._settings.model_name

    @property
    def model_version(self) -> str:
        return self._settings.model_version

    @property
    def dimension(self) -> int | None:
        return self._dimension

    def _load(self) -> Any:
        # 快速路径：已加载完成时无锁返回（_model 只会在持锁时由 None 变为实例）
        if self._model is not None:
            return self._model
        with self._load_lock:
            # 双重检查：等待锁期间可能已由其他线程完成加载或记录失败
            if self._model is not None:
                return self._model
            if self._error is not None:
                raise RuntimeError(self._error)
            try:
                from sentence_transformers import SentenceTransformer

                model = SentenceTransformer(self._settings.model_name, device=self._settings.device)
                getter = getattr(model, "get_embedding_dimension", None) or getattr(
                    model, "get_sentence_embedding_dimension", None
                )
                dimension = getter() if getter is not None else None
                if dimension is None:
                    probe = model.encode(["dimension-probe"], normalize_embeddings=True)
                    dimension = len(probe[0])
                dimension = int(dimension)
                if dimension != self._settings.expected_dimension:
                    raise RuntimeError(
                        f"模型向量维度 {dimension} 与配置 EXPECTED_DIMENSION={self._settings.expected_dimension} 不一致"
                    )
                self._model = model
                self._dimension = dimension
                return model
            except Exception as exc:  # noqa: BLE001 - 模型加载失败保持 ready=503，不泄露堆栈
                self._error = f"模型加载失败：{type(exc).__name__}: {exc}"
                raise RuntimeError(self._error) from exc

    def readiness(self) -> tuple[bool, str]:
        try:
            self._load()
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
        return True, "ok"

    def encode(self, texts: list[str], *, normalize: bool = True) -> list[list[float]]:
        model = self._load()
        vectors = model.encode(
            texts,
            normalize_embeddings=normalize,
            batch_size=min(32, max(1, len(texts))),
            show_progress_bar=False,
        )
        return [[round(float(value), 6) for value in vector] for vector in vectors]


class EmbedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texts: list[str] = Field(min_length=1)
    normalize: bool = True


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": {"code": code, "message": message}})


def create_app(
    settings: EmbeddingSettings | None = None,
    *,
    encoder: Any | None = None,
) -> FastAPI:
    resolved = settings or EmbeddingSettings.from_env()
    app = FastAPI(title="HeritageLink Model Embedding", version="0.1.0")
    app.state.settings = resolved
    resolved_encoder = encoder or SentenceTransformerEncoder(resolved)
    app.state.encoder = resolved_encoder

    class _Unauthorized(Exception):
        pass

    async def require_token(
        x_internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    ) -> None:
        if resolved.api_token and (
            not x_internal_token or not hmac.compare_digest(x_internal_token, resolved.api_token)
        ):
            raise _Unauthorized()

    @app.exception_handler(_Unauthorized)
    async def _unauthorized_handler(_request: Request, _exc: _Unauthorized) -> JSONResponse:
        return _error_response(401, "UNAUTHORIZED", "内部 Embedding 令牌无效")

    @app.get("/health/live")
    async def health_live() -> dict[str, Any]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def health_ready() -> JSONResponse:
        ready, reason = await asyncio.to_thread(resolved_encoder.readiness)
        if not ready:
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable", "checks": {"model": reason}},
            )
        dimension = getattr(resolved_encoder, "dimension", None) or resolved.expected_dimension
        return JSONResponse(
            status_code=200,
            content={
                "status": "ready",
                "checks": {"model": "ok"},
                "model": getattr(resolved_encoder, "model_name", resolved.display_name or resolved.model_name),
                "model_version": getattr(resolved_encoder, "model_version", resolved.model_version),
                "dimension": dimension,
            },
        )

    @app.post("/embed", dependencies=[Depends(require_token)])
    async def embed(payload: EmbedRequest) -> JSONResponse:
        ready, reason = await asyncio.to_thread(resolved_encoder.readiness)
        if not ready:
            return _error_response(503, "MODEL_NOT_READY", reason or "Embedding 模型未就绪")
        if len(payload.texts) > resolved.max_batch_size:
            return _error_response(
                400,
                "BATCH_TOO_LARGE",
                f"单次最多 {resolved.max_batch_size} 条文本",
            )
        for text in payload.texts:
            if not text.strip():
                return _error_response(400, "INVALID_TEXT", "文本不能为空")
            if len(text) > resolved.max_text_chars:
                return _error_response(
                    400,
                    "TEXT_TOO_LONG",
                    f"单条文本长度不得超过 {resolved.max_text_chars} 字符",
                )
        started = time.perf_counter()
        try:
            vectors = await asyncio.to_thread(resolved_encoder.encode, payload.texts, normalize=payload.normalize)
        except Exception as exc:  # noqa: BLE001 - 统一返回可重试错误，不泄露内部细节
            return _error_response(
                503,
                "EMBEDDING_FAILED",
                f"Embedding 计算失败：{type(exc).__name__}",
            )
        expected_dimension = getattr(resolved_encoder, "dimension", None) or resolved.expected_dimension
        if len(vectors) != len(payload.texts) or any(
            not isinstance(vector, list) or len(vector) != expected_dimension for vector in vectors
        ):
            return _error_response(503, "EMBEDDING_FAILED", "Embedding 输出维度或条数不符合预期")
        dimension = len(vectors[0]) if vectors else expected_dimension
        return JSONResponse(
            status_code=200,
            content={
                "model": getattr(resolved_encoder, "model_name", resolved.display_name or resolved.model_name),
                "model_version": getattr(resolved_encoder, "model_version", resolved.model_version),
                "dimension": dimension,
                "normalized": payload.normalize,
                "embeddings": vectors,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )

    return app
