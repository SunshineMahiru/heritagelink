"""市场与定价接口路由（P3-09，接口规范 6.1 / 6.2 / 6.10 / 6.11）。"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from app.api.auth import get_current_principal
from app.api.works import get_idempotency_service
from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.core.idempotency import IdempotencyService
from app.db.market_store import SqlAlchemyMarketStore
from app.schemas.market import ConfirmPricingRequest, PricingRequest
from app.services.auth import Principal
from app.services.market import MarketService

router = APIRouter(prefix="/api/v1/market", tags=["market"], route_class=StrictJSONRoute)


def get_market_service(request: Request) -> MarketService:
    database = request.app.state.database
    if not database.configured:
        raise ApiError(503, 50301, "数据库服务暂不可用")
    storage = getattr(request.app.state, "object_storage", None)
    signer = storage.sign_stored_url if storage is not None else None
    return MarketService(SqlAlchemyMarketStore(database), url_signer=signer)


@router.get("/trends", status_code=200)
async def get_trends(
    request: Request,
    craft_type: Annotated[str, Query()],
    sub_type: Annotated[str | None, Query()] = None,
    style: Annotated[str | None, Query()] = None,
    time_range: Annotated[str, Query()] = "6m",
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[MarketService, Depends(get_market_service)] = ...,
) -> Response:
    data = await service.get_trends(
        principal, craft_type=craft_type, sub_type=sub_type, style=style, time_range=time_range
    )
    return success_response(request, data, status_code=200)


@router.get("/matches/{work_id}", status_code=200)
async def get_matches(
    work_id: int,
    request: Request,
    status: Annotated[str | None, Query()] = None,
    min_score: Annotated[Decimal | None, Query(ge=0, le=1)] = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[MarketService, Depends(get_market_service)] = ...,
) -> Response:
    data = await service.list_matches(
        principal, work_id=work_id, status=status, min_score=min_score, page=page, page_size=page_size
    )
    return success_response(request, data, status_code=200)


@router.post("/pricing", status_code=200)
async def create_pricing(
    payload: PricingRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[MarketService, Depends(get_market_service)] = ...,
) -> Response:
    data = await service.create_pricing(principal, payload)
    return success_response(request, data, status_code=200)


@router.post("/pricing/simulate", status_code=200)
async def simulate_pricing(
    payload: PricingRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[MarketService, Depends(get_market_service)] = ...,
) -> Response:
    data = await service.simulate_pricing(principal, payload)
    return success_response(request, data, status_code=200)


@router.post("/pricing/{pricing_id}/confirm", status_code=200)
async def confirm_pricing(
    pricing_id: int,
    payload: ConfirmPricingRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[MarketService, Depends(get_market_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    route = f"POST /api/v1/market/pricing/{pricing_id}/confirm"
    replay = await idempotency.begin(
        user_id=principal.user.id,
        method="POST",
        route=route,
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
        data = await service.confirm_pricing(principal, pricing_id, payload)
    except Exception:
        await idempotency.release(user_id=principal.user.id, method="POST", route=route, key=idempotency_key)
        raise
    response = success_response(request, data, status_code=200)
    await idempotency.complete(
        user_id=principal.user.id,
        method="POST",
        route=route,
        key=idempotency_key,
        status_code=200,
        body=json.loads(response.body),
    )
    return response
