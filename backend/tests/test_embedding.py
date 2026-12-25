"""知识库 Embedding HTTP 客户端测试（P2-11）：请求契约、鉴权、维度校验与异常映射。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.services.embedding import (
    EmbeddingServiceError,
    HttpEmbedder,
    build_embedder,
    parse_embedding_response,
)


def _transport(*, status: int = 200, payload: object | None = None, seen: list[httpx.Request] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": {"code": "FAILED", "message": "x"}})
        return httpx.Response(200, json=payload)

    return httpx.MockTransport(handler)


def test_http_embedder_request_contract_and_response() -> None:
    seen: list[httpx.Request] = []
    payload = {
        "model": "BAAI/bge-base-zh-v1.5",
        "model_version": "bge-base-zh-v1.5",
        "dimension": 4,
        "normalized": True,
        "embeddings": [[0.1, 0.2, 0.3, 0.4]],
    }
    embedder = HttpEmbedder(
        base_url="http://embedding.internal:8101/",
        timeout_seconds=3,
        internal_token="secret",
        expected_dimension=4,
        transport=_transport(payload=payload, seen=seen),
    )

    async def scenario() -> None:
        vector = await embedder.embed_query("青花瓷分水技法")
        assert vector == [0.1, 0.2, 0.3, 0.4]

    asyncio.run(scenario())
    assert len(seen) == 1
    request = seen[0]
    assert str(request.url) == "http://embedding.internal:8101/embed"
    assert request.headers["X-Internal-Token"] == "secret"
    assert json.loads(request.content) == {"texts": ["青花瓷分水技法"], "normalize": True}


def test_http_embedder_batch_and_no_token() -> None:
    seen: list[httpx.Request] = []
    payload = {"dimension": 4, "embeddings": [[0.0, 0.0, 0.0, 1.0], [1.0, 0.0, 0.0, 0.0]]}
    embedder = HttpEmbedder(
        base_url="http://embedding.internal:8101",
        expected_dimension=4,
        transport=_transport(payload=payload, seen=seen),
    )

    async def scenario() -> None:
        vectors = await embedder.embed_texts(["青花瓷", "苏绣"])
        assert len(vectors) == 2

    asyncio.run(scenario())
    assert "X-Internal-Token" not in seen[0].headers


def test_http_embedder_rejects_bad_responses_and_status() -> None:
    async def run(payload: object | None = None, status: int = 200) -> None:
        embedder = HttpEmbedder(
            base_url="http://embedding.internal:8101",
            expected_dimension=4,
            transport=_transport(status=status, payload=payload),
        )
        with pytest.raises(EmbeddingServiceError):
            await embedder.embed_query("青花瓷")

    asyncio.run(run(status=503))
    asyncio.run(run(payload={"dimension": 4, "embeddings": []}))
    asyncio.run(run(payload={"dimension": 3, "embeddings": [[0.1, 0.2, 0.3]]}))
    asyncio.run(run(payload={"dimension": 4, "embeddings": [[0.1, 0.2, 0.3]]}))
    asyncio.run(run(payload={"dimension": 4, "embeddings": [["x", 0, 0, 0]]}))
    with pytest.raises(EmbeddingServiceError):
        parse_embedding_response(
            {"dimension": 4, "embeddings": [[float("nan"), 0, 0, 0]]}, expected_count=1, expected_dimension=4
        )
    with pytest.raises(EmbeddingServiceError):
        asyncio.run(HttpEmbedder(base_url="http://x", expected_dimension=4).embed_query(" "))
    with pytest.raises(ValueError):
        HttpEmbedder(base_url="  ")


def test_parse_embedding_response_and_build_embedder() -> None:
    payload = {"dimension": 2, "embeddings": [[1, 2]]}
    assert parse_embedding_response(payload, expected_count=1, expected_dimension=2) == [[1.0, 2.0]]
    with pytest.raises(EmbeddingServiceError):
        parse_embedding_response({"embeddings": [[1, 2]]}, expected_count=2, expected_dimension=2)

    assert build_embedder(SimpleNamespace(embedding_base_url=None)) is None
    built = build_embedder(
        SimpleNamespace(
            embedding_base_url="http://embedding:8101",
            embedding_timeout_seconds=5,
            embedding_api_token="tok",
            embedding_dimension=768,
        )
    )
    assert isinstance(built, HttpEmbedder)
    assert built.base_url == "http://embedding:8101"
    assert built.expected_dimension == 768


def test_knowledge_service_uses_http_embedder_vector_path() -> None:
    from datetime import UTC, datetime

    from app.services.knowledge import KnowledgeChunk, KnowledgeService

    payload = {"dimension": 4, "embeddings": [[0.25, 0.5, 0.75, 1.0]]}
    embedder = HttpEmbedder(
        base_url="http://embedding.internal:8101",
        expected_dimension=4,
        transport=_transport(payload=payload),
    )
    query_vectors: list[list[float]] = []

    class Store:
        async def list_chunks(self, **kwargs):
            raise AssertionError("向量路径成功时不应走关键词候选")

        async def vector_search(self, *, embedding, craft_type, sub_type, doc_type, top_k):
            query_vectors.append(embedding)
            return [
                KnowledgeChunk(
                    doc_id=1,
                    parent_doc_id=1,
                    title="青花瓷分水技法",
                    content="青花分水",
                    craft_type="ceramic",
                    sub_type="blue_and_white",
                    doc_type="technique",
                    source="中国非物质文化遗产网",
                    source_url="https://example.com/1",
                    collected_at=datetime(2026, 12, 20, tzinfo=UTC),
                    chunk_index=0,
                    similarity=0.88,
                )
            ][:top_k]

        async def get_doc(self, doc_id):
            return None

    service = KnowledgeService(Store(), embedder=embedder)
    result = asyncio.run(service.search(object(), query="青花分水", craft_type="ceramic", top_k=3))
    assert result["degraded"] is False
    assert result["items"][0]["similarity"] == 0.88
    assert query_vectors == [[0.25, 0.5, 0.75, 1.0]]
