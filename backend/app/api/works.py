"""作品接口路由（P3-03，接口规范 3.2~3.9）。"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, Response, UploadFile

from app.api.auth import get_auth_service, get_current_principal
from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.core.idempotency import IdempotencyService
from app.db.uploads_store import SqlAlchemyUploadStore
from app.db.works_store import SqlAlchemyWorksStore
from app.schemas.works import WorkCreateRequest, WorkUnpublishRequest, WorkUpdateRequest
from app.services.auth import AuthService, Principal
from app.services.uploads import UploadService
from app.services.works import WorksService, serialize_work

router = APIRouter(prefix="/api/v1/works", tags=["works"], route_class=StrictJSONRoute)

_CREATE_ROUTE = "POST /api/v1/works"


def get_works_service(request: Request) -> WorksService:
    """按应用状态构造作品 Service（测试可覆盖为内存 Store 实现）。"""

    database = request.app.state.database
    if not database.configured:
        raise ApiError(503, 50301, "数据库服务暂不可用")
    storage = getattr(request.app.state, "object_storage", None)
    signer = storage.sign_stored_url if storage is not None else None
    limiter = getattr(request.app.state, "rate_limiter", None)
    return WorksService(SqlAlchemyWorksStore(database), url_signer=signer, limiter=limiter)


def get_upload_service(request: Request) -> UploadService:
    database = request.app.state.database
    if not database.configured:
        raise ApiError(503, 50301, "数据库服务暂不可用")
    storage = getattr(request.app.state, "object_storage", None)
    if storage is None:
        raise ApiError(503, 50301, "对象存储暂不可用")
    settings = request.app.state.settings
    return UploadService(
        SqlAlchemyUploadStore(database),
        storage,
        limiter=request.app.state.rate_limiter,
        max_upload_bytes=settings.max_upload_bytes,
        expire_hours=settings.upload_expire_hours,
        signed_url_ttl_seconds=settings.signed_url_ttl_seconds,
    )


def get_idempotency_service(request: Request) -> IdempotencyService:
    return IdempotencyService(request.app.state.idempotency_store)


async def get_optional_principal(
    service: Annotated[AuthService, Depends(get_auth_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> Principal | None:
    """公开接口的可选登录态：携带凭证则校验，无效凭证按 401 返回。"""

    if not authorization:
        return None
    return await get_current_principal(service, authorization)


@router.post("/upload-image", status_code=201)
async def upload_work_image(
    request: Request,
    file: Annotated[UploadFile, File()],
    purpose: Annotated[str, Form()] = "work",
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[UploadService, Depends(get_upload_service)] = ...,
) -> Response:
    limit = request.app.state.settings.max_upload_bytes
    raw = await file.read(limit + 1)
    await file.close()
    data = await service.upload(principal, raw=raw, purpose=purpose)
    return success_response(request, data, status_code=201)


@router.post("", status_code=201)
async def create_work(
    payload: WorkCreateRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[WorksService, Depends(get_works_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    replay = await idempotency.begin(
        user_id=principal.user.id,
        method="POST",
        route=_CREATE_ROUTE,
        key=idempotency_key,
        payload=payload.model_dump(mode="json"),
    )
    if replay is not None:
        return Response(
            content=json.dumps(replay.body, ensure_ascii=False),
            status_code=replay.status_code,
            media_type="application/json",
        )
    try:
        record, images = await service.create(principal, payload)
        data = serialize_work(record, images, detail=True, url_signer=service.url_signer)
    except Exception:
        await idempotency.release(user_id=principal.user.id, method="POST", route=_CREATE_ROUTE, key=idempotency_key)
        raise
    response = success_response(request, data, status_code=201)
    await idempotency.complete(
        user_id=principal.user.id,
        method="POST",
        route=_CREATE_ROUTE,
        key=idempotency_key,
        status_code=201,
        body=json.loads(response.body),
    )
    return response


@router.get("", status_code=200)
async def list_public_works(
    request: Request,
    keyword: Annotated[str | None, Query(max_length=100)] = None,
    craft_type: Annotated[str | None, Query()] = None,
    sub_type: Annotated[str | None, Query()] = None,
    style: Annotated[list[str] | None, Query()] = None,
    price_min: Annotated[Decimal | None, Query(ge=0, le=Decimal("99999999.99"))] = None,
    price_max: Annotated[Decimal | None, Query(ge=0, le=Decimal("99999999.99"))] = None,
    inheritor_id: Annotated[int | None, Query(ge=1)] = None,
    sort: Annotated[str, Query()] = "created_at_desc",
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    service: Annotated[WorksService, Depends(get_works_service)] = ...,
) -> Response:
    data = await service.list_public(
        keyword=keyword,
        craft_type=craft_type,
        sub_type=sub_type,
        styles=style,
        price_min=price_min,
        price_max=price_max,
        inheritor_id=inheritor_id,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return success_response(request, data, status_code=200)


@router.get("/mine", status_code=200)
async def list_my_works(
    request: Request,
    keyword: Annotated[str | None, Query(max_length=100)] = None,
    craft_type: Annotated[str | None, Query()] = None,
    sub_type: Annotated[str | None, Query()] = None,
    style: Annotated[list[str] | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
    review_status: Annotated[str | None, Query()] = None,
    sort: Annotated[str, Query()] = "created_at_desc",
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[WorksService, Depends(get_works_service)] = ...,
) -> Response:
    data = await service.list_mine(
        principal,
        keyword=keyword,
        craft_type=craft_type,
        sub_type=sub_type,
        styles=style,
        status=status,
        review_status=review_status,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return success_response(request, data, status_code=200)


@router.get("/{work_id}/similar-styles", status_code=200)
async def similar_style_works(
    work_id: int,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[WorksService, Depends(get_works_service)] = ...,
) -> Response:
    data = await service.similar_style_works(principal, work_id, limit=limit)
    return success_response(request, data, status_code=200)


@router.get("/{work_id}", status_code=200)
async def get_work_detail(
    work_id: int,
    request: Request,
    principal: Annotated[Principal | None, Depends(get_optional_principal)] = None,
    service: Annotated[WorksService, Depends(get_works_service)] = ...,
) -> Response:
    record, images = await service.get_detail(principal, work_id)
    return success_response(
        request, serialize_work(record, images, detail=True, url_signer=service.url_signer), status_code=200
    )


@router.put("/{work_id}", status_code=200)
async def update_work(
    work_id: int,
    payload: WorkUpdateRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[WorksService, Depends(get_works_service)] = ...,
) -> Response:
    record, images = await service.update(principal, work_id, payload)
    return success_response(
        request, serialize_work(record, images, detail=True, url_signer=service.url_signer), status_code=200
    )


@router.delete("/{work_id}", status_code=204)
async def delete_work(
    work_id: int,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[WorksService, Depends(get_works_service)] = ...,
) -> Response:
    await service.delete(principal, work_id)
    return Response(status_code=204)


@router.post("/{work_id}/unpublish", status_code=200)
async def unpublish_work(
    work_id: int,
    payload: WorkUnpublishRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[WorksService, Depends(get_works_service)] = ...,
) -> Response:
    record, images = await service.unpublish(principal, work_id, payload)
    return success_response(
        request, serialize_work(record, images, detail=True, url_signer=service.url_signer), status_code=200
    )
