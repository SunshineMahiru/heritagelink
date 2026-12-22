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

    async def vector_search(
        self,
        *,
        embedding: list[float],
        craft_type: str | None,
        sub_type: str | None,
        doc_type: str | None,
        top_k: int,
    ) -> list[KnowledgeChunk]:
        clause, params = self._build_filters(craft_type, sub_type, doc_type)
        params["embedding"] = "[" + ",".join(f"{value:.6f}" for value in embedding) + "]"
        params["top_k"] = top_k
        query = text(
            f"SELECT {_COLUMNS}, 1 - (embedding <=> CAST(:embedding AS vector)) AS similarity "
            f"FROM knowledge_docs WHERE {clause} AND embedding IS NOT NULL "
            "ORDER BY embedding <=> CAST(:embedding AS vector) ASC, id DESC LIMIT :top_k"
        )
        async with self._database.session_factory() as session:
            rows = (await session.execute(query, params)).mappings().all()
        return [KnowledgeChunk(**_chunk_row(row)) for row in rows]

    async def get_doc(self, doc_id: int) -> KnowledgeChunk | None:
        query = text(f"SELECT {_COLUMNS} FROM knowledge_docs WHERE id = :doc_id")
        async with self._database.session_factory() as session:
            row = (await session.execute(query, {"doc_id": doc_id})).mappings().one_or_none()
        return _chunk_from_row(row) if row else None


def _chunk_row(row: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["similarity"] = float(data.get("similarity") or 0.0)
    return data
