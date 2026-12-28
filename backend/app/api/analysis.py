"""作品分析任务与分析结果接口路由（P3-03 / P3-28，接口规范 3.10~3.12）。"""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response

from app.api.auth import get_current_principal
from app.api.works import get_idempotency_service
from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.core.idempotency import IdempotencyService
from app.schemas.agent import AnalysisTaskCreateRequest
from app.services.analysis import AnalysisService
from app.services.auth import Principal

router = APIRouter(prefix="/api/v1", tags=["analysis"], route_class=StrictJSONRoute)


def get_analysis_service(request: Request) -> AnalysisService:
    stack = getattr(request.app.state, "agent_stack", None)
    if stack is not None:
        return stack.analysis_service
    service = getattr(request.app.state, "analysis_service", None)
    if service is not None:
        return service
    raise ApiError(503, 50301, "分析服务暂不可用")


def _replay_response(replay) -> Response:
    return Response(
        content=json.dumps(replay.body, ensure_ascii=False),
        status_code=replay.status_code,
        media_type="application/json",
    )


@router.post("/works/{work_id}/analysis", status_code=202)
async def create_analysis_task(
    work_id: Annotated[int, Path(ge=1)],
    payload: AnalysisTaskCreateRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AnalysisService, Depends(get_analysis_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    route = f"POST /api/v1/works/{work_id}/analysis"
    replay = await idempotency.begin(
        user_id=principal.user.id,
        method="POST",
        route=route,
        key=idempotency_key,
        payload=payload.model_dump(mode="json"),
    )
    if replay is not None:
        return _replay_response(replay)
    # IdempotencyService 已完成键格式校验，这里传入规范化后的键
    assert idempotency_key is not None
    try:
        data = await service.create_analysis_task(principal, work_id, payload, idempotency_key=idempotency_key.strip())
    except Exception:
        await idempotency.release(user_id=principal.user.id, method="POST", route=route, key=idempotency_key)
        raise
    response = success_response(request, data, status_code=202)
    await idempotency.complete(
        user_id=principal.user.id,
        method="POST",
        route=route,
        key=idempotency_key,
        status_code=202,
        body=json.loads(response.body),
    )
    return response


@router.get("/analysis-tasks/{task_id}", status_code=200)
async def get_analysis_task(
    task_id: Annotated[int, Path(ge=1)],
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AnalysisService, Depends(get_analysis_service)] = ...,
) -> Response:
    data = await service.get_analysis_task(principal, task_id)
    return success_response(request, data, status_code=200)


@router.get("/works/{work_id}/analysis", status_code=200)
async def get_work_analysis(
    work_id: Annotated[int, Path(ge=1)],
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AnalysisService, Depends(get_analysis_service)] = ...,
) -> Response:
    data = await service.get_work_analysis(principal, work_id)
    return success_response(request, data, status_code=200)
