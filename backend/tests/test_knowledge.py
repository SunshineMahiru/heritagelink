"""知识库检索测试（P3-04）：关键词降级、排序、截断、引用与向量优先。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from app.core.errors import ApiError
from app.services.knowledge import (
    KnowledgeChunk,
    KnowledgeService,
    build_snippet,
    keyword_similarity,
    validate_query,
)

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)


def _chunk(
    doc_id: int,
    title: str,
    content: str,
    *,
    craft_type: str = "ceramic",
    sub_type: str | None = "blue_and_white",
    parent_doc_id: int | None = None,
) -> KnowledgeChunk:
    return KnowledgeChunk(
        doc_id=doc_id,
        parent_doc_id=parent_doc_id if parent_doc_id is not None else doc_id,
        title=title,
        content=content,
        craft_type=craft_type,
        sub_type=sub_type,
        doc_type="technique",
        source="中国非物质文化遗产网",
        source_url=f"https://example.com/doc/{doc_id}",
        collected_at=NOW,
        chunk_index=0,
    )


class InMemoryKnowledgeStore:
    def __init__(self, chunks: list[KnowledgeChunk]) -> None:
        self.chunks = chunks
        self.vector_queries: list[list[float]] = []
        self.fail_vector = False

    async def list_chunks(self, *, craft_type, sub_type, doc_type, limit):
        items = [
            chunk
            for chunk in self.chunks
            if (craft_type is None or chunk.craft_type == craft_type)
            and (sub_type is None or chunk.sub_type == sub_type)
            and (doc_type is None or chunk.doc_type == doc_type)
        ]
        return items[:limit]

    async def vector_search(self, *, embedding, craft_type, sub_type, doc_type, top_k, min_similarity=0.0):
        if self.fail_vector:
            raise RuntimeError("embedding timeout")
        self.vector_queries.append(embedding)
        items = await self.list_chunks(craft_type=craft_type, sub_type=sub_type, doc_type=doc_type, limit=50)
        for index, item in enumerate(items):
            item.similarity = max(0.0, 0.95 - index * 0.1)
        return items[:top_k]

    async def get_doc(self, doc_id):
        return next((chunk for chunk in self.chunks if chunk.doc_id == doc_id), None)


class FakeEmbedder:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    async def embed_query(self, text: str):
        self.calls.append(text)
        if self.fail:
            raise RuntimeError("bge unavailable")
        return [0.1] * 768


def _chunks() -> list[KnowledgeChunk]:
    return [
        _chunk(1, "青花瓷分水技法", "青花瓷绘制讲究分水技法，青花发色与钴料纯度有关。" * 5),
        _chunk(2, "粉彩瓷工艺", "粉彩瓷在釉上彩绘，色彩柔和，青花瓷与粉彩瓷常被对比。" * 3, sub_type="famille_rose"),
        _chunk(3, "刺绣针法", "苏绣针法细密，青花瓷纹样也常被刺绣借鉴。", craft_type="embroidery", sub_type="su_xiu"),
        _chunk(4, "无关文档", "这是一篇与检索词完全无关的文字。"),
    ]


def test_keyword_similarity_and_snippet() -> None:
    assert keyword_similarity("分水技法", "青花瓷分水技法", "青花瓷绘制讲究分水技法") > 0.7
    assert keyword_similarity("不存在的词", "青花瓷", "内容") == 0.0
    assert keyword_similarity("青花瓷 分水", "青花瓷分水技法", "分水技法") > 0.5
    long_content = "前缀" * 300 + "青花瓷技法" + "后缀" * 200
    snippet = build_snippet(long_content, "青花瓷技法")
    assert len(snippet) <= 500 and "青花瓷技法" in snippet


def test_search_validation() -> None:
    with pytest.raises(ApiError) as exc_info:
        validate_query("  ", craft_type=None, sub_type=None, doc_type=None, top_k=5)
    assert exc_info.value.code == 40001
    for kwargs in (
        {"craft_type": "jade"},
        {"craft_type": "general", "sub_type": "blue_and_white"},
        {"craft_type": "ceramic", "sub_type": "su_xiu"},
        {"sub_type": "blue_and_white"},
        {"doc_type": "unknown"},
        {"top_k": 11},
    ):
        with pytest.raises(ApiError) as exc_info:
            validate_query("青花", **{**{"craft_type": None, "sub_type": None, "doc_type": None, "top_k": 5}, **kwargs})
        assert exc_info.value.code == 40001


def test_keyword_fallback_ranking_filters_and_citations() -> None:
    store = InMemoryKnowledgeStore(_chunks())
    service = KnowledgeService(store, embedder=None)

    async def scenario() -> None:
        result = await service.search(object(), query="青花瓷 分水", craft_type="ceramic", top_k=2)
        assert result["degraded"] is True
        assert result["query"] == "青花瓷 分水"
        assert len(result["items"]) == 2
        scores = [item["similarity"] for item in result["items"]]
        assert scores == sorted(scores, reverse=True)
        top = result["items"][0]
        assert top["doc_id"] == 1
        assert top["chunk_id"] == 1
        assert top["parent_doc_id"] == 1
        assert top["source"] == "中国非物质文化遗产网"
        assert top["source_url"] == "https://example.com/doc/1"
        assert top["chunk_index"] == 0
        assert len(top["snippet"]) <= 500
        assert result["search_mode"] == "keyword"
        assert result["query_version"] == "kw-v1"

        # 子类过滤：只返回粉彩瓷
        filtered = await service.search(object(), query="青花瓷", craft_type="ceramic", sub_type="famille_rose")
        assert [item["doc_id"] for item in filtered["items"]] == [2]

        # 无命中返回空列表而不是错误
        empty = await service.search(object(), query="完全不相关xyz", craft_type="ceramic")
        assert empty["items"] == [] and empty["total"] == 0

    asyncio.run(scenario())


def test_vector_search_priority_and_degrade_on_error() -> None:
    chunks = _chunks()
    store = InMemoryKnowledgeStore(chunks)
    embedder = FakeEmbedder()
    service = KnowledgeService(store, embedder=embedder)

    async def scenario() -> None:
        result = await service.search(object(), query="青花 分水", craft_type="ceramic", top_k=2)
        assert result["degraded"] is False
        assert result["search_mode"] == "vector"
        assert result["query_version"] == "vec-v1"
        assert embedder.calls == ["青花 分水"]
        assert store.vector_queries and len(store.vector_queries[0]) == 768
        assert [item["doc_id"] for item in result["items"]] == [1, 2]
        assert result["items"][0]["similarity"] == 0.95

        failing_store = InMemoryKnowledgeStore(_chunks())
        failing_store.fail_vector = True
        degraded_service = KnowledgeService(failing_store, embedder=FakeEmbedder())
        degraded = await degraded_service.search(object(), query="青花瓷 分水", craft_type="ceramic")
        assert degraded["degraded"] is True
        assert degraded["search_mode"] == "keyword"
        assert degraded["query_version"] == "kw-v1"
        assert degraded["items"][0]["doc_id"] == 1

    asyncio.run(scenario())


def test_doc_detail_and_not_found() -> None:
    service = KnowledgeService(InMemoryKnowledgeStore(_chunks()))

    async def scenario() -> None:
        detail = await service.get_doc(object(), 1)
        assert detail["title"] == "青花瓷分水技法"
        assert detail["parent_doc_id"] == 1
        assert detail["collected_at"] == "2026-12-20T10:00:00Z"
        assert detail["source_url"] == "https://example.com/doc/1"
        with pytest.raises(ApiError) as exc_info:
            await service.get_doc(object(), 999)
        assert exc_info.value.code == 40401

    asyncio.run(scenario())
