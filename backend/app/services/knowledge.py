"""知识库检索服务（P3-04，接口规范 5.1 / 5.2）。

默认优先使用向量检索（PgVector 精确余弦扫描，Top-K），本地 BGE Embedding 服务未接入
或检索异常时降级为关键词检索并在响应中标记 ``degraded=true``；关键词降级也不可用
（存储异常）时返回 50301。检索结果只返回知识库文档来源与片段，不编造内容。
"""

from __future__ import annotations

import re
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
VECTOR_MIN_SIMILARITY = 0.35
MAX_CHUNKS_PER_PARENT = 2
SNIPPET_LIMIT = 500
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[a-z0-9_]+")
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
    rerank_score: float = 0.0


class Embedder(Protocol):
    async def embed_query(self, text: str) -> list[float]: ...


class KnowledgeStore(Protocol):
    async def list_chunks(
        self, *, craft_type: str | None, sub_type: str | None, doc_type: str | None, limit: int
    ) -> list[KnowledgeChunk]: ...

    async def vector_search(
        self,
        *,
        embedding: list[float],
        craft_type: str | None,
        sub_type: str | None,
        doc_type: str | None,
        top_k: int,
        min_similarity: float = 0.0,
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


def _query_terms(query: str) -> list[str]:
    """把查询拆成关键词项：英文/数字词 + 中文二元组（中文无空格也能召回）。"""

    lowered = query.lower()
    terms: list[str] = list(_WORD_RE.findall(lowered))
    cjk_chars = _CJK_RE.findall(lowered)
    if len(cjk_chars) >= 2:
        bigrams = [cjk_chars[index] + cjk_chars[index + 1] for index in range(len(cjk_chars) - 1)]
        # 二元组去重且保持顺序；同时过滤纯虚词组合对结果影响有限，保留全部以保证召回。
        seen: set[str] = set()
        for gram in bigrams:
            if gram not in seen:
                seen.add(gram)
                terms.append(gram)
    elif len(cjk_chars) == 1:
        terms.append(cjk_chars[0])
    if not terms:
        terms = [lowered.strip()] if lowered.strip() else []
    return [term for term in terms if term]


def keyword_similarity(query: str, title: str, content: str) -> float:
    """确定性关键词相似度（0~1）：按英文词 + 中文二元组召回，标题命中权重高于正文。"""

    terms = _query_terms(query)
    if not terms:
        return 0.0
    title_lower = title.lower()
    content_lower = content.lower()
    total = 0.0
    for term in terms:
        term_score = 0.0
        if term in title_lower:
            term_score += 0.6
        if term in content_lower:
            term_score += 0.4 + min(0.2, 0.05 * max(content_lower.count(term) - 1, 0))
        total += min(term_score, 1.0)
    return round(min(total / len(terms), 1.0), 4)


def build_snippet(content: str, query: str, limit: int = SNIPPET_LIMIT) -> str:
    cleaned = " ".join(content.split())
    if len(cleaned) <= limit:
        return cleaned
    terms = _query_terms(query)
    lowered = cleaned.lower()
    position = -1
    for term in terms:
        position = lowered.find(term)
        if position >= 0:
            break
    start = max(position - 100, 0) if position > 100 else 0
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
                await self._assert_embedding_consistency()
                try:
                    raw_chunks = await self._store.vector_search(
                        embedding=embedding,
                        craft_type=craft_type,
                        sub_type=sub_type,
                        doc_type=doc_type,
                        top_k=max(top_k * 4, 20),
                        min_similarity=VECTOR_MIN_SIMILARITY,
                    )
                except TypeError as exc:
                    # 兼容未声明 min_similarity 参数的旧存储实现（阈值仍在服务层二次过滤）。
                    if "min_similarity" not in str(exc):
                        raise
                    raw_chunks = await self._store.vector_search(
                        embedding=embedding,
                        craft_type=craft_type,
                        sub_type=sub_type,
                        doc_type=doc_type,
                        top_k=max(top_k * 4, 20),
                    )
                candidates = self._filter_by_threshold(raw_chunks, min_similarity=VECTOR_MIN_SIMILARITY)
                candidates = self._rule_rerank(normalized, candidates)
                candidates = await self._merge_keyword_candidates(
                    normalized,
                    candidates,
                    craft_type=craft_type,
                    sub_type=sub_type,
                    doc_type=doc_type,
                    top_k=top_k,
                )
                chunks = self._diversify(candidates, top_k)
            except ApiError:
                raise
            except Exception:  # noqa: BLE001 - 向量服务异常降级关键词检索，不向用户暴露细节
                degraded = True
                chunks = []
        else:
            degraded = True

        if not chunks:
            degraded = True
            terms = _query_terms(normalized)
            try:
                keyword_search = getattr(self._store, "keyword_search", None)
                if callable(keyword_search):
                    candidates = await keyword_search(
                        query=normalized,
                        terms=terms,
                        craft_type=craft_type,
                        sub_type=sub_type,
                        doc_type=doc_type,
                        limit=max(top_k * 30, 200),
                    )
                else:
                    # 回退实现扫描全量候选（不再固定截断最新 500 块导致最旧子块永远检索不到）。
                    candidates = await self._store.list_chunks(
                        craft_type=craft_type, sub_type=sub_type, doc_type=doc_type, limit=100000
                    )
            except Exception as exc:  # noqa: BLE001 - 关键词降级也不可用时返回 50301
                raise ApiError(503, 50301, "知识库服务暂不可用") from exc
            scored: list[KnowledgeChunk] = []
            for chunk in candidates:
                similarity = keyword_similarity(normalized, chunk.title, chunk.content)
                if similarity >= SIMILARITY_THRESHOLD:
                    chunk.similarity = similarity
                    scored.append(chunk)
            scored.sort(key=lambda item: (-item.similarity, -item.doc_id))
            chunks = self._filter_and_diversify(scored, top_k, min_similarity=SIMILARITY_THRESHOLD)

        items = [
            {
                # 统一语义契约：doc_id = parent_doc_id（父文档 ID，用于 get_doc/展示来源），
                # chunk_id = 检索子块在 knowledge_docs 的自增主键（用于片段定位）。
                "doc_id": chunk.parent_doc_id if chunk.parent_doc_id is not None else chunk.doc_id,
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

    @staticmethod
    def _filter_by_threshold(candidates: list[KnowledgeChunk], *, min_similarity: float) -> list[KnowledgeChunk]:
        filtered: list[KnowledgeChunk] = []
        for chunk in candidates:
            similarity = max(0.0, min(float(chunk.similarity), 1.0))
            if similarity < min_similarity:
                continue
            chunk.similarity = similarity
            filtered.append(chunk)
        return filtered

    @staticmethod
    def _rule_rerank(query: str, candidates: list[KnowledgeChunk]) -> list[KnowledgeChunk]:
        """轻量可解释重排：向量相似度 0.7 + 题名/正文词法匹配 0.3，不引入额外模型依赖。"""

        for chunk in candidates:
            lexical = keyword_similarity(query, chunk.title, chunk.content)
            chunk.rerank_score = round(0.7 * chunk.similarity + 0.3 * lexical, 6)
        candidates.sort(key=lambda item: (-item.rerank_score, -item.similarity, -item.doc_id))
        return candidates

    async def _merge_keyword_candidates(
        self,
        query: str,
        vector_candidates: list[KnowledgeChunk],
        *,
        craft_type: str | None,
        sub_type: str | None,
        doc_type: str | None,
        top_k: int,
    ) -> list[KnowledgeChunk]:
        """混合检索：若存储支持数据库关键词检索，将其结果与向量候选融合补召回。"""

        keyword_search = getattr(self._store, "keyword_search", None)
        if not callable(keyword_search):
            return vector_candidates
        try:
            keyword_rows = await keyword_search(
                query=query,
                terms=_query_terms(query),
                craft_type=craft_type,
                sub_type=sub_type,
                doc_type=doc_type,
                limit=max(top_k * 10, 50),
            )
        except Exception:  # noqa: BLE001 - 关键词补召回失败不影响向量主路径
            return vector_candidates
        merged: dict[int, KnowledgeChunk] = {item.doc_id: item for item in vector_candidates}
        for item in keyword_rows:
            lexical = max(0.0, min(float(item.similarity) if item.similarity else 0.0, 1.0))
            computed = keyword_similarity(query, item.title, item.content)
            lexical = max(lexical, computed)
            if lexical < 0.25:
                continue
            existing = merged.get(item.doc_id)
            if existing is not None:
                # 已命中的向量候选：用词法分修正重排分，原 similarity 保留向量值。
                existing.rerank_score = max(existing.rerank_score, round(0.7 * existing.similarity + 0.3 * lexical, 6))
                continue
            if lexical < 0.45:
                continue
            item.similarity = round(lexical, 4)
            item.rerank_score = round(0.5 * lexical, 6)
            merged[item.doc_id] = item
        ordered = list(merged.values())
        ordered.sort(key=lambda item: (-item.rerank_score, -item.similarity, -item.doc_id))
        return ordered

    @staticmethod
    def _diversify(candidates: list[KnowledgeChunk], top_k: int) -> list[KnowledgeChunk]:
        """限制同一父文档最多保留 2 条，避免 Top-K 被同一篇文章占满。"""

        selected: list[KnowledgeChunk] = []
        per_parent: dict[int, int] = {}
        for chunk in candidates:
            parent = chunk.parent_doc_id if chunk.parent_doc_id is not None else chunk.doc_id
            if per_parent.get(parent, 0) >= MAX_CHUNKS_PER_PARENT:
                continue
            selected.append(chunk)
            per_parent[parent] = per_parent.get(parent, 0) + 1
            if len(selected) >= top_k:
                break
        return selected

    def _filter_and_diversify(
        self, candidates: list[KnowledgeChunk], top_k: int, *, min_similarity: float
    ) -> list[KnowledgeChunk]:
        """关键词降级路径：阈值过滤 + 相似度排序 + 父文档多样性限制。"""

        filtered = self._filter_by_threshold(candidates, min_similarity=min_similarity)
        filtered.sort(key=lambda item: (-item.similarity, -item.doc_id))
        return self._diversify(filtered, top_k)

    async def _assert_embedding_consistency(self) -> None:
        """在线查询前校验 Embedding 模型与库内向量模型版本一致，防止不同模型空间混算余弦。"""

        embed_model = getattr(self._embedder, "model", None)
        embed_version = getattr(self._embedder, "model_version", None)
        signature_getter = getattr(self._store, "embedding_signature", None)
        if not embed_model or not embed_version or not callable(signature_getter):
            return
        stored = await signature_getter()
        if stored is None:
            return
        if stored != (str(embed_model), str(embed_version)):
            raise ApiError(500, 50003, "Embedding 模型版本与知识库已存向量不一致，请使用 --rebuild-all 全量重建索引")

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
