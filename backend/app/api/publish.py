"""发布管理接口路由（P3-10，接口规范 7.2~7.9）。"""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from app.api.auth import get_current_principal
from app.api.works import get_idempotency_service
from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.core.idempotency import IdempotencyService
from app.db.publish_store import SqlAlchemyPublishStore
from app.schemas.publish import (
    DraftCreateRequest,
    DraftRejectRequest,
    DraftUpdateRequest,
    GenerateCopyRequest,
    PublishConfirmRequest,
)
from app.services.auth import Principal
from app.services.publish import PublishService

router = APIRouter(prefix="/api/v1/publish", tags=["publish"], route_class=StrictJSONRoute)

_GENERATE_ROUTE = "POST /api/v1/publish/generate-copy"
_DRAFT_CREATE_ROUTE = "POST /api/v1/publish/drafts"
_CONFIRM_ROUTE = "POST /api/v1/publish/confirm"


def get_publish_service(request: Request) -> PublishService:
    stack = getattr(request.app.state, "agent_stack", None)
    if stack is not None:
        return stack.publish_service
    database = request.app.state.database
    if not database.configured:
        raise ApiError(503, 50301, "数据库服务暂不可用")
    settings = request.app.state.settings
    return PublishService(
        SqlAlchemyPublishStore(database),
        app_base_url=settings.app_base_url,
        session_starter=getattr(request.app.state, "agent_service", None),
    )


def _replay_response(replay) -> Response:
    return Response(
        content=json.dumps(replay.body, ensure_ascii=False),
        status_code=replay.status_code,
        media_type="application/json",
    )


@router.post("/generate-copy", status_code=202)
async def generate_copy(
    payload: GenerateCopyRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[PublishService, Depends(get_publish_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    replay = await idempotency.begin(
        user_id=principal.user.id,
        method="POST",
        route=_GENERATE_ROUTE,
        key=idempotency_key,
        payload=payload.model_dump(mode="json"),
    )
    if replay is not None:
        return _replay_response(replay)
    try:
        data = await service.generate_copy(principal, payload)
    except Exception:
        await idempotency.release(user_id=principal.user.id, method="POST", route=_GENERATE_ROUTE, key=idempotency_key)
        raise
    response = success_response(request, data, status_code=202)
    await idempotency.complete(
        user_id=principal.user.id,
        method="POST",
        route=_GENERATE_ROUTE,
        key=idempotency_key,
        status_code=202,
        body=json.loads(response.body),
    )
    return response


@router.get("/drafts", status_code=200)
async def list_drafts(
    request: Request,
    work_id: Annotated[int | None, Query(ge=1)] = None,
    content_type: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
    sort: Annotated[str, Query()] = "updated_at_desc",
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[PublishService, Depends(get_publish_service)] = ...,
) -> Response:
    data = await service.list_drafts(
        principal,
        work_id=work_id,
        content_type=content_type,
        status=status,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return success_response(request, data, status_code=200)


@router.post("/drafts", status_code=201)
async def create_draft(
    payload: DraftCreateRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[PublishService, Depends(get_publish_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    replay = await idempotency.begin(
        user_id=principal.user.id,
        method="POST",
        route=_DRAFT_CREATE_ROUTE,
        key=idempotency_key,
        payload=payload.model_dump(mode="json"),
    )
    if replay is not None:
        return _replay_response(replay)
    try:
        data = await service.create_draft(principal, payload)
    except Exception:
        await idempotency.release(
            user_id=principal.user.id, method="POST", route=_DRAFT_CREATE_ROUTE, key=idempotency_key
        )
        raise
    response = success_response(request, data, status_code=201)
    await idempotency.complete(
        user_id=principal.user.id,
        method="POST",
        route=_DRAFT_CREATE_ROUTE,
        key=idempotency_key,
        status_code=201,
        body=json.loads(response.body),
    )
    return response


@router.get("/drafts/{draft_id}", status_code=200)
async def get_draft(
    draft_id: int,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[PublishService, Depends(get_publish_service)] = ...,
) -> Response:
    data = await service.get_draft(principal, draft_id)
    return success_response(request, data, status_code=200)


@router.put("/drafts/{draft_id}", status_code=200)
async def update_draft(
    draft_id: int,
    payload: DraftUpdateRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[PublishService, Depends(get_publish_service)] = ...,
) -> Response:
    data = await service.update_draft(principal, draft_id, payload)
    return success_response(request, data, status_code=200)


@router.post("/drafts/{draft_id}/reject", status_code=200)
async def reject_draft(
    draft_id: int,
    payload: DraftRejectRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[PublishService, Depends(get_publish_service)] = ...,
) -> Response:
    data = await service.reject_draft(principal, draft_id, payload)
    return success_response(request, data, status_code=200)


@router.post("/confirm", status_code=201)
async def confirm_publish(
    payload: PublishConfirmRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[PublishService, Depends(get_publish_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    replay = await idempotency.begin(
        user_id=principal.user.id,
        method="POST",
        route=_CONFIRM_ROUTE,
        key=idempotency_key,
        payload=payload.model_dump(mode="json"),
    )
    if replay is not None:
        return _replay_response(replay)
    try:
        data = await service.confirm_publish(principal, payload)
    except Exception:
        await idempotency.release(user_id=principal.user.id, method="POST", route=_CONFIRM_ROUTE, key=idempotency_key)
        raise
    response = success_response(request, data, status_code=201)
    await idempotency.complete(
        user_id=principal.user.id,
        method="POST",
        route=_CONFIRM_ROUTE,
        key=idempotency_key,
        status_code=201,
        body=json.loads(response.body),
    )
    return response


@router.get("/records", status_code=200)
async def list_publish_records(
    request: Request,
    work_id: Annotated[int | None, Query(ge=1)] = None,
    platform: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[PublishService, Depends(get_publish_service)] = ...,
) -> Response:
    data = await service.list_records(
        principal, work_id=work_id, platform=platform, status=status, page=page, page_size=page_size
    )
    return success_response(request, data, status_code=200)
