"""知识库 Embedding HTTP 客户端（P2-11）。

独立 BGE Embedding 服务契约（与 ``model.embedding.app`` 对齐）：

- ``POST {base_url}/embed``，Header ``X-Internal-Token``（服务端配置后必填）；
- 请求：``{"texts": ["..."], "normalize": true}``；
- 响应：``{"model", "model_version", "dimension", "normalized", "embeddings": [[...]]}``。

客户端校验响应结构、向量条数与维度；任何异常都抛出 :class:`EmbeddingServiceError`，
由 ``KnowledgeService`` 捕获并降级关键词检索，不向用户泄露内部细节。
"""

from __future__ import annotations

from typing import Any

import httpx

DEFAULT_EMBEDDING_DIMENSION = 768
DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 10.0


class EmbeddingServiceError(RuntimeError):
    """Embedding 服务调用失败或响应不合法。"""


class HttpEmbedder:
    """通过 HTTP 调用独立 Embedding 服务的 ``Embedder`` 实现。"""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = DEFAULT_EMBEDDING_TIMEOUT_SECONDS,
        internal_token: str | None = None,
        expected_dimension: int = DEFAULT_EMBEDDING_DIMENSION,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        cleaned = base_url.strip().rstrip("/")
        if not cleaned:
            raise ValueError("Embedding 服务地址不能为空")
        self._base_url = cleaned
        self._timeout_seconds = timeout_seconds
        self._internal_token = internal_token
        self._expected_dimension = expected_dimension
        self._transport = transport
        # 最近一次 /embed 响应声明的模型标识，供知识检索校验库内向量模型空间一致。
        self.model: str | None = None
        self.model_version: str | None = None

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def expected_dimension(self) -> int:
        return self._expected_dimension

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            raise EmbeddingServiceError("Embedding 输入不能为空")
        if any(not isinstance(text, str) or not text.strip() for text in texts):
            raise EmbeddingServiceError("Embedding 输入包含空文本")
        headers: dict[str, str] = {}
        if self._internal_token:
            headers["X-Internal-Token"] = self._internal_token
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    f"{self._base_url}/embed",
                    json={"texts": texts, "normalize": True},
                    headers=headers,
                )
        except httpx.HTTPError as exc:
            raise EmbeddingServiceError("Embedding 服务请求失败") from exc
        if response.status_code != 200:
            raise EmbeddingServiceError(f"Embedding 服务返回非 200 状态码：{response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise EmbeddingServiceError("Embedding 服务响应不是合法 JSON") from exc
        vectors = parse_embedding_response(
            payload,
            expected_count=len(texts),
            expected_dimension=self._expected_dimension,
        )
        model = payload.get("model")
        version = payload.get("model_version")
        self.model = str(model).strip() if model else None
        self.model_version = str(version).strip() if version else None
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self.embed_texts([text])
        return vectors[0]


def parse_embedding_response(
    payload: Any,
    *,
    expected_count: int,
    expected_dimension: int,
) -> list[list[float]]:
    """校验 ``/embed`` 响应并转换为浮点向量列表。"""

    if not isinstance(payload, dict):
        raise EmbeddingServiceError("Embedding 响应必须为 JSON 对象")
    embeddings = payload.get("embeddings")
    if not isinstance(embeddings, list) or len(embeddings) != expected_count:
        raise EmbeddingServiceError("Embedding 响应向量条数与请求不一致")
    dimension = payload.get("dimension")
    if dimension is not None and dimension != expected_dimension:
        raise EmbeddingServiceError("Embedding 服务向量维度与配置不一致")
    vectors: list[list[float]] = []
    for item in embeddings:
        if not isinstance(item, list) or len(item) != expected_dimension:
            raise EmbeddingServiceError("Embedding 向量维度不符合预期")
        try:
            vector = [float(value) for value in item]
        except (TypeError, ValueError) as exc:
            raise EmbeddingServiceError("Embedding 向量包含非数值元素") from exc
        if any(value != value or value in {float("inf"), float("-inf")} for value in vector):
            raise EmbeddingServiceError("Embedding 向量包含非法数值")
        vectors.append(vector)
    return vectors


def build_embedder(settings: Any) -> HttpEmbedder | None:
    """按配置构造 Embedder；未配置 ``EMBEDDING_BASE_URL`` 时返回 None（走关键词降级）。"""

    base_url = getattr(settings, "embedding_base_url", None)
    if not base_url:
        return None
    return HttpEmbedder(
        base_url=str(base_url),
        timeout_seconds=float(getattr(settings, "embedding_timeout_seconds", DEFAULT_EMBEDDING_TIMEOUT_SECONDS)),
        internal_token=getattr(settings, "embedding_api_token", None),
        expected_dimension=int(getattr(settings, "embedding_dimension", DEFAULT_EMBEDDING_DIMENSION)),
    )
