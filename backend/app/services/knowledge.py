"""知识库检索服务（P3-04，接口规范 5.1 / 5.2）。

默认优先使用向量检索（PgVector 精确余弦扫描，Top-K），本地 BGE Embedding 服务未接入
或检索异常时降级为关键词检索并在响应中标记 ``degraded=true``；关键词降级也不可用
（存储异常）时返回 50301。检索结果只返回知识库文档来源与片段，不编造内容。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from app.core.errors import ApiError
from app.services.works import format_time

GENERAL_CRAFT = "general"
CRAFT_TYPES = ("ceramic", "embroidery", GENERAL_CRAFT)
SUB_TYPES = {"ceramic": {"blue_and_white", "famille_rose"}, "embroidery": {"su_xiu", "xiang_xiu"}}
DOC_TYPES = ("technique", "history", "market", "policy", "case")
SIMILARITY_THRESHOLD = 0.1
SNIPPET_LIMIT = 500
# 检索版本随实际命中的检索通道变化：向量检索（pgvector 余弦，BGE 768）与关键词降级分开标识，
# 不再统一写死为关键词版本，便于智能体回答与日志追溯“这次检索到底用了哪条通道/版本”。
VECTOR_QUERY_VERSION = "vec-v1"
KEYWORD_QUERY_VERSION = "kw-v1"


@dataclass
class KnowledgeChunk:
    doc_id: int
    parent_doc_id: int | None
    title: str
    content: str
    craft_type: str
    sub_type: str | None
    doc_type: str
    source: str | None
    source_url: str | None
    collected_at: datetime | None
    chunk_index: int
    similarity: float = 0.0


class Embedder(Protocol):
    async def embed_query(self, text: str) -> list[float]: ...


class KnowledgeStore(Protocol):
    async def list_chunks(
        self, *, craft_type: str | None, sub_type: str | None, doc_type: str | None, limit: int
    ) -> list[KnowledgeChunk]: ...

    async def vector_search(
        self, *, embedding: list[float], craft_type: str | None, sub_type: str | None, doc_type: str | None, top_k: int
    ) -> list[KnowledgeChunk]: ...

    async def get_doc(self, doc_id: int) -> KnowledgeChunk | None: ...


def validate_query(
    query: str, *, craft_type: str | None, sub_type: str | None, doc_type: str | None, top_k: int
) -> str:
    cleaned = query.strip()
    if not 1 <= len(cleaned) <= 200:
        raise ApiError(400, 40001, "检索词长度须为 1~200 字符")
    if craft_type is not None:
        if craft_type not in CRAFT_TYPES:
            raise ApiError(400, 40001, "知识分类编码不合法")
        if sub_type is not None:
            if craft_type == GENERAL_CRAFT:
                raise ApiError(400, 40001, "综合类知识不接受子类筛选")
            if sub_type not in SUB_TYPES[craft_type]:
                raise ApiError(400, 40001, "子类编码须与工艺类型一致")
    elif sub_type is not None:
        raise ApiError(400, 40001, "提供子类时必须同时提供工艺类型")
    if doc_type is not None and doc_type not in DOC_TYPES:
        raise ApiError(400, 40001, "文档类型不合法")
    if not 1 <= top_k <= 10:
        raise ApiError(400, 40001, "top_k 须为 1~10")
    return cleaned


def keyword_similarity(query: str, title: str, content: str) -> float:
    """确定性关键词相似度（0~1）：标题命中 +0.7，正文出现每次 +0.1（上限 0.5），按词数归一。"""

    terms = [term for term in query.lower().split() if term]
    if not terms:
        terms = [query.lower()]
    score = 0.0
    title_lower = title.lower()
    content_lower = content.lower()
    for term in terms:
        if term in title_lower:
            score += 0.7
        hits = content_lower.count(term)
        if hits:
            score += min(0.5, 0.1 * hits)
    return round(min(score / max(len(terms), 1), 1.0), 4)


def build_snippet(content: str, query: str, limit: int = SNIPPET_LIMIT) -> str:
    cleaned = " ".join(content.split())
    if len(cleaned) <= limit:
        return cleaned
    position = cleaned.lower().find(query.lower().split()[0]) if query.split() else -1
    start = max(position - 100, 0) if position > 0 else 0
    return cleaned[start : start + limit]


class KnowledgeService:
    def __init__(self, store: KnowledgeStore, *, embedder: Embedder | None = None, clock: Any | None = None) -> None:
        self._store = store
        self._embedder = embedder
        self._clock = clock or (lambda: datetime.now(UTC))

    async def search(
        self,
        principal: Any,
        *,
        query: str,
        craft_type: str | None = None,
        sub_type: str | None = None,
        doc_type: str | None = None,
        top_k: int = 5,
    ) -> dict[str, Any]:
        normalized = validate_query(query, craft_type=craft_type, sub_type=sub_type, doc_type=doc_type, top_k=top_k)
        degraded = False
        chunks: list[KnowledgeChunk] = []
        if self._embedder is not None:
            try:
                embedding = await self._embedder.embed_query(normalized)
                chunks = await self._store.vector_search(
                    embedding=embedding, craft_type=craft_type, sub_type=sub_type, doc_type=doc_type, top_k=top_k
                )
                for chunk in chunks:
                    chunk.similarity = max(0.0, min(float(chunk.similarity), 1.0))
            except Exception:  # noqa: BLE001 - 向量服务异常降级关键词检索，不向用户暴露细节
                degraded = True
                chunks = []
        else:
            degraded = True

        if not chunks and (degraded or not chunks):
            try:
                candidates = await self._store.list_chunks(
                    craft_type=craft_type, sub_type=sub_type, doc_type=doc_type, limit=500
                )
            except Exception as exc:  # noqa: BLE001 - 关键词降级也不可用时返回 50301
                raise ApiError(503, 50301, "知识库服务暂不可用") from exc
            degraded = True
            scored: list[KnowledgeChunk] = []
            for chunk in candidates:
                similarity = keyword_similarity(normalized, chunk.title, chunk.content)
                if similarity >= SIMILARITY_THRESHOLD:
                    chunk.similarity = similarity
                    scored.append(chunk)
            scored.sort(key=lambda item: (-item.similarity, -item.doc_id))
            chunks = scored[:top_k]

        items = [
            {
                # doc_id 沿用接口规范 5.1 的“文档块 ID”（knowledge_docs 分块行主键）；
                # parent_doc_id 为原文档 ID，chunk_id 为分块标识；三者同时返回，供智能体区分引用粒度。
                "doc_id": chunk.doc_id,
                "chunk_id": chunk.doc_id,
                "parent_doc_id": chunk.parent_doc_id if chunk.parent_doc_id is not None else chunk.doc_id,
                "title": chunk.title,
                "snippet": build_snippet(chunk.content, normalized),
                "source": chunk.source,
                "source_url": chunk.source_url,
                "similarity": round(chunk.similarity, 4),
                "chunk_index": chunk.chunk_index,
            }
            for chunk in chunks
        ]
        search_mode = "keyword" if degraded else "vector"
        query_version = KEYWORD_QUERY_VERSION if degraded else VECTOR_QUERY_VERSION
        return {
            "items": items,
            "total": len(items),
            "query": normalized,
            "degraded": degraded,
            "search_mode": search_mode,
            "query_version": query_version,
        }

    async def get_doc(self, principal: Any, doc_id: int) -> dict[str, Any]:
        doc = await self._store.get_doc(doc_id)
        if doc is None:
            raise ApiError(404, 40401, "资源不存在")
        return {
            "doc_id": doc.doc_id,
            "parent_doc_id": doc.parent_doc_id,
            "title": doc.title,
            "content": doc.content,
            "craft_type": doc.craft_type,
            "sub_type": doc.sub_type,
            "doc_type": doc.doc_type,
            "source": doc.source,
            "source_url": doc.source_url,
            "collected_at": format_time(doc.collected_at),
            "chunk_index": doc.chunk_index,
        }
