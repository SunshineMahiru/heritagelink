"""知识库接口路由（P3-04，接口规范 5.1 / 5.2）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.auth import get_current_principal
from app.core.errors import ApiError, success_response
from app.db.knowledge_store import SqlAlchemyKnowledgeStore
from app.services.auth import Principal
from app.services.embedding import build_embedder
from app.services.knowledge import KnowledgeService

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])


def get_knowledge_service(request: Request) -> KnowledgeService:
    database = request.app.state.database
    if not database.configured:
        raise ApiError(503, 50301, "数据库服务暂不可用")
    embedder = build_embedder(request.app.state.settings)
    return KnowledgeService(SqlAlchemyKnowledgeStore(database), embedder=embedder)


@router.get("/search", status_code=200)
async def search_knowledge(
    request: Request,
    query: Annotated[str, Query(max_length=200)],
    craft_type: Annotated[str | None, Query()] = None,
    sub_type: Annotated[str | None, Query()] = None,
    doc_type: Annotated[str | None, Query()] = None,
    top_k: Annotated[int, Query(ge=1, le=10)] = 5,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)] = ...,
) -> Response:
    data = await service.search(
        principal, query=query, craft_type=craft_type, sub_type=sub_type, doc_type=doc_type, top_k=top_k
    )
    return success_response(request, data, status_code=200)


@router.get("/docs/{doc_id}", status_code=200)
async def get_knowledge_doc(
    doc_id: int,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)] = ...,
) -> Response:
    data = await service.get_doc(principal, doc_id)
    return success_response(request, data, status_code=200)
