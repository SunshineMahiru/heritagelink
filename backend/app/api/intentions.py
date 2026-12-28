"""对接意向接口路由（P3-29，接口规范 6.3~6.9）。"""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response

from app.api.auth import get_current_principal
from app.api.works import get_idempotency_service
from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.core.idempotency import IdempotencyService
from app.db.intention_store import SqlAlchemyIntentionStore
from app.schemas.intention import (
    IntentionCreateRequest,
    IntentionReplyCreateRequest,
    IntentionStatusUpdateRequest,
)
from app.services.auth import Principal
from app.services.intentions import IntentionService

router = APIRouter(prefix="/api/v1/market", tags=["market"], route_class=StrictJSONRoute)


def get_intention_service(request: Request) -> IntentionService:
    database = request.app.state.database
    if not database.configured:
        raise ApiError(503, 50301, "数据库服务暂不可用")
    timezone_name = getattr(request.app.state.settings, "app_timezone", "Asia/Shanghai")
    return IntentionService(SqlAlchemyIntentionStore(database), timezone_name=timezone_name)


def _replay_response(replay) -> Response:
    return Response(
        content=json.dumps(replay.body, ensure_ascii=False),
        status_code=replay.status_code,
        media_type="application/json",
    )


async def _create_with_idempotency(
    *,
    request: Request,
    principal: Principal,
    idempotency: IdempotencyService,
    idempotency_key: str | None,
    route: str,
    payload: IntentionCreateRequest,
    creator,
) -> Response:
    replay = await idempotency.begin(
        user_id=principal.user.id,
        method="POST",
        route=route,
        key=idempotency_key,
        payload=payload.model_dump(mode="json"),
    )
    if replay is not None:
        return _replay_response(replay)
    try:
        data = await creator()
    except Exception:
        await idempotency.release(user_id=principal.user.id, method="POST", route=route, key=idempotency_key)
        raise
    response = success_response(request, data, status_code=201)
    await idempotency.complete(
        user_id=principal.user.id,
        method="POST",
        route=route,
        key=idempotency_key,
        status_code=201,
        body=json.loads(response.body),
    )
    return response


@router.post("/matches/{match_id}/interest", status_code=201)
async def create_intention_from_match(
    match_id: Annotated[int, Path(ge=1)],
    payload: IntentionCreateRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[IntentionService, Depends(get_intention_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    route = f"POST /api/v1/market/matches/{match_id}/interest"
    return await _create_with_idempotency(
        request=request,
        principal=principal,
        idempotency=idempotency,
        idempotency_key=idempotency_key,
        route=route,
        payload=payload,
        creator=lambda: service.create_from_match(principal, match_id, payload),
    )


@router.post("/works/{work_id}/interests", status_code=201)
async def create_intention_from_work(
    work_id: int,
    payload: IntentionCreateRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[IntentionService, Depends(get_intention_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    route = f"POST /api/v1/market/works/{work_id}/interests"
    return await _create_with_idempotency(
        request=request,
        principal=principal,
        idempotency=idempotency,
        idempotency_key=idempotency_key,
        route=route,
        payload=payload,
        creator=lambda: service.create_from_work(principal, work_id, payload),
    )


@router.get("/interests/received", status_code=200)
async def list_received_intentions(
    request: Request,
    status: Annotated[str | None, Query()] = None,
    work_id: Annotated[int | None, Query(ge=1)] = None,
    sort: Annotated[str, Query()] = "created_at_desc",
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[IntentionService, Depends(get_intention_service)] = ...,
) -> Response:
    data = await service.list_received(
        principal, status=status, work_id=work_id, sort=sort, page=page, page_size=page_size
    )
    return success_response(request, data, status_code=200)


@router.get("/interests/sent", status_code=200)
async def list_sent_intentions(
    request: Request,
    status: Annotated[str | None, Query()] = None,
    work_id: Annotated[int | None, Query(ge=1)] = None,
    sort: Annotated[str, Query()] = "created_at_desc",
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[IntentionService, Depends(get_intention_service)] = ...,
) -> Response:
    data = await service.list_sent(principal, status=status, work_id=work_id, sort=sort, page=page, page_size=page_size)
    return success_response(request, data, status_code=200)


@router.get("/interests/{intention_id}", status_code=200)
async def get_intention_detail(
    intention_id: Annotated[int, Path(ge=1)],
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[IntentionService, Depends(get_intention_service)] = ...,
) -> Response:
    data = await service.get_detail(principal, intention_id)
    return success_response(request, data, status_code=200)


@router.post("/interests/{intention_id}/replies", status_code=201)
async def create_intention_reply(
    intention_id: int,
    payload: IntentionReplyCreateRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[IntentionService, Depends(get_intention_service)] = ...,
) -> Response:
    data = await service.add_reply(principal, intention_id, payload)
    return success_response(request, data, status_code=201)


@router.patch("/interests/{intention_id}/status", status_code=200)
async def update_intention_status(
    intention_id: int,
    payload: IntentionStatusUpdateRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[IntentionService, Depends(get_intention_service)] = ...,
) -> Response:
    data = await service.update_status(principal, intention_id, payload)
    return success_response(request, data, status_code=200)
