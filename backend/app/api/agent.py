"""智能体会话接口路由（P3-28，接口规范 4.2~4.10）。"""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from app.api.auth import get_current_principal
from app.api.works import get_idempotency_service
from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.core.idempotency import IdempotencyService
from app.schemas.agent import (
    AgentConfirmRequest,
    AgentMessageCreateRequest,
    AgentSessionCreateRequest,
    AgentSessionTitleUpdateRequest,
)
from app.services.agent import AgentService
from app.services.auth import Principal

router = APIRouter(prefix="/api/v1/agent", tags=["agent"], route_class=StrictJSONRoute)

_CREATE_ROUTE = "POST /api/v1/agent/sessions"


def get_agent_service(request: Request) -> AgentService:
    stack = getattr(request.app.state, "agent_stack", None)
    if stack is not None:
        return stack.agent_service
    service = getattr(request.app.state, "agent_service", None)
    if service is not None:
        return service
    raise ApiError(503, 50301, "智能体服务暂不可用")


def _replay_response(replay) -> Response:
    return Response(
        content=json.dumps(replay.body, ensure_ascii=False),
        status_code=replay.status_code,
        media_type="application/json",
    )


@router.post("/sessions", status_code=202)
async def create_session(
    payload: AgentSessionCreateRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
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
        return _replay_response(replay)
    try:
        data = await service.create_session(principal, payload)
    except Exception:
        await idempotency.release(user_id=principal.user.id, method="POST", route=_CREATE_ROUTE, key=idempotency_key)
        raise
    response = success_response(request, data, status_code=202)
    await idempotency.complete(
        user_id=principal.user.id,
        method="POST",
        route=_CREATE_ROUTE,
        key=idempotency_key,
        status_code=202,
        body=json.loads(response.body),
    )
    return response


@router.get("/sessions", status_code=200)
async def list_sessions(
    request: Request,
    session_type: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
    work_id: Annotated[int | None, Query(ge=1)] = None,
    user_id: Annotated[int | None, Query(ge=1)] = None,
    sort: Annotated[str, Query()] = "updated_at_desc",
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
) -> Response:
    data = await service.list_sessions(
        principal,
        session_type=session_type,
        status=status,
        work_id=work_id,
        user_id=user_id,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return success_response(request, data, status_code=200)


@router.get("/sessions/{session_id}", status_code=200)
async def get_session(
    session_id: int,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
) -> Response:
    data = await service.get_session(principal, session_id)
    return success_response(request, data, status_code=200)


@router.delete("/sessions/{session_id}", status_code=200)
async def delete_session(
    session_id: int,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
) -> Response:
    data = await service.delete_session(principal, session_id)
    return success_response(request, data, status_code=200)


@router.patch("/sessions/{session_id}", status_code=200)
async def update_session_title(
    session_id: int,
    payload: AgentSessionTitleUpdateRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
) -> Response:
    data = await service.update_session_title(principal, session_id, payload.title)
    return success_response(request, data, status_code=200)


@router.post("/sessions/{session_id}/messages", status_code=202)
async def send_message(
    session_id: int,
    payload: AgentMessageCreateRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    route = f"POST /api/v1/agent/sessions/{session_id}/messages"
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
        data = await service.send_message(principal, session_id, payload)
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


@router.get("/sessions/{session_id}/messages", status_code=200)
async def list_messages(
    session_id: int,
    request: Request,
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
) -> Response:
    data = await service.list_messages(
        principal, session_id, after_sequence=after_sequence, page=page, page_size=page_size
    )
    return success_response(request, data, status_code=200)


@router.get("/sessions/{session_id}/tool-calls", status_code=200)
async def list_tool_calls(
    session_id: int,
    request: Request,
    tool_name: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    status: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
) -> Response:
    data = await service.list_tool_calls(
        principal, session_id, tool_name=tool_name, status=status, page=page, page_size=page_size
    )
    return success_response(request, data, status_code=200)


@router.post("/sessions/{session_id}/confirm", status_code=202)
async def confirm_session(
    session_id: int,
    payload: AgentConfirmRequest,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    route = f"POST /api/v1/agent/sessions/{session_id}/confirm"
    if idempotency_key is not None:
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
        data = await service.confirm(principal, session_id, payload)
    except Exception:
        if idempotency_key is not None:
            await idempotency.release(user_id=principal.user.id, method="POST", route=route, key=idempotency_key)
        raise
    response = success_response(request, data, status_code=202)
    if idempotency_key is not None:
        await idempotency.complete(
            user_id=principal.user.id,
            method="POST",
            route=route,
            key=idempotency_key,
            status_code=202,
            body=json.loads(response.body),
        )
    return response


@router.post("/sessions/{session_id}/interrupt", status_code=200)
async def interrupt_session(
    session_id: int,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
) -> Response:
    data = await service.interrupt(principal, session_id)
    return success_response(request, data, status_code=200)


@router.post("/sessions/{session_id}/resume", status_code=202)
async def resume_session(
    session_id: int,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[AgentService, Depends(get_agent_service)] = ...,
    idempotency: Annotated[IdempotencyService, Depends(get_idempotency_service)] = ...,
) -> Response:
    route = f"POST /api/v1/agent/sessions/{session_id}/resume"
    replay = await idempotency.begin(
        user_id=principal.user.id,
        method="POST",
        route=route,
        key=idempotency_key,
        payload={},
    )
    if replay is not None:
        return _replay_response(replay)
    try:
        data = await service.resume(principal, session_id)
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
