"""知识库 PostgreSQL 存储（P3-04）：精确向量扫描 + 关键词降级候选读取。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import text

from app.db.session import Database
from app.services.knowledge import KnowledgeChunk

_COLUMNS = (
    "id AS doc_id, parent_doc_id, title, content, craft_type, sub_type, doc_type, "
    "source, source_url, collected_at, chunk_index"
)
_BASE_FILTERS = "index_status = 'indexed'"


def _chunk_from_row(row: Mapping[str, Any]) -> KnowledgeChunk:
    return KnowledgeChunk(**dict(row))


class SqlAlchemyKnowledgeStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    @staticmethod
    def _build_filters(
        craft_type: str | None, sub_type: str | None, doc_type: str | None
    ) -> tuple[str, dict[str, Any]]:
        clauses = [_BASE_FILTERS]
        params: dict[str, Any] = {}
        if craft_type is not None:
            clauses.append("craft_type = :craft_type")
            params["craft_type"] = craft_type
        if sub_type is not None:
            clauses.append("sub_type = :sub_type")
            params["sub_type"] = sub_type
        if doc_type is not None:
            clauses.append("doc_type = :doc_type")
            params["doc_type"] = doc_type
        return " AND ".join(clauses), params

    async def list_chunks(
        self, *, craft_type: str | None, sub_type: str | None, doc_type: str | None, limit: int
    ) -> list[KnowledgeChunk]:
        clause, params = self._build_filters(craft_type, sub_type, doc_type)
        params["limit"] = limit
        query = text(
            f"SELECT {_COLUMNS} FROM knowledge_docs WHERE {clause} AND parent_doc_id IS NOT NULL "
            "ORDER BY id DESC LIMIT :limit"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, params)).mappings().all()
        return [_chunk_from_row(row) for row in rows]

    async def keyword_search(
        self,
        *,
        query: str,
        terms: list[str],
        craft_type: str | None,
        sub_type: str | None,
        doc_type: str | None,
        limit: int,
    ) -> list[KnowledgeChunk]:
        """数据库侧中文关键词检索：pg_trgm GIN 索引 + 二元组 ILIKE，避免整表按 id 截断。"""

        clause, params = self._build_filters(craft_type, sub_type, doc_type)
        params["query"] = query
        params["limit"] = limit
        patterns: list[str] = []
        for index, term in enumerate(terms):
            if not term:
                continue
            safe = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params[f"p{index}"] = f"%{safe}%"
            patterns.append(f"title ILIKE :p{index} ESCAPE '\\' OR content ILIKE :p{index} ESCAPE '\\'")
        match_clause = "(" + " OR ".join(patterns) + ")" if patterns else "TRUE"
        query_sql = text(
            f"SELECT {_COLUMNS}, similarity(title || ' ' || content, :query) AS similarity "
            f"FROM knowledge_docs WHERE {clause} AND parent_doc_id IS NOT NULL AND {match_clause} "
            "ORDER BY similarity(title || ' ' || content, :query) DESC, id DESC LIMIT :limit"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query_sql, params)).mappings().all()
        return [KnowledgeChunk(**_chunk_row(row)) for row in rows]

    async def vector_search(
        self,
        *,
        embedding: list[float],
        craft_type: str | None,
        sub_type: str | None,
        doc_type: str | None,
        top_k: int,
        min_similarity: float = 0.0,
    ) -> list[KnowledgeChunk]:
        clause, params = self._build_filters(craft_type, sub_type, doc_type)
        params["embedding"] = "[" + ",".join(f"{value:.6f}" for value in embedding) + "]"
        params["top_k"] = top_k
        params["min_similarity"] = min_similarity
        query = text(
            f"SELECT {_COLUMNS}, 1 - (embedding <=> CAST(:embedding AS vector)) AS similarity "
            f"FROM knowledge_docs WHERE {clause} AND embedding IS NOT NULL "
            "AND 1 - (embedding <=> CAST(:embedding AS vector)) >= :min_similarity "
            "ORDER BY embedding <=> CAST(:embedding AS vector) ASC, id DESC LIMIT :top_k"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, params)).mappings().all()
        return [KnowledgeChunk(**_chunk_row(row)) for row in rows]

    async def embedding_signature(self) -> tuple[str, str] | None:
        query = text(
            "SELECT DISTINCT embedding_model, embedding_model_version FROM knowledge_docs "
            "WHERE embedding IS NOT NULL AND embedding_model IS NOT NULL LIMIT 3"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query)).all()
        if not rows:
            return None
        signatures = {(str(row[0]), str(row[1])) for row in rows}
        if len(signatures) > 1:
            return ("__MIXED__", "__MIXED__")
        return next(iter(signatures))

    async def get_doc(self, doc_id: int) -> KnowledgeChunk | None:
        query = text(f"SELECT {_COLUMNS} FROM knowledge_docs WHERE id = :doc_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"doc_id": doc_id})).mappings().one_or_none()
        return _chunk_from_row(row) if row else None


def _chunk_row(row: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["similarity"] = float(data.get("similarity") or 0.0)
    return data
