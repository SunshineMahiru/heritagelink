"""认证接口路由（P3-02，接口规范 v1.3 2.2~2.7 节）。

所有路径位于 ``/api/v1/auth``；成功与错误响应统一由 ``app.core.errors`` 包装。
路由通过 ``get_auth_service`` 获取业务服务，测试可替换为内存 Store 实现。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response

from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.core.security import REFRESH_COOKIE_NAME, clear_refresh_cookie, set_refresh_cookie
from app.db.auth_store import SqlAlchemyAuthStore
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    RegisterVerificationCodeRequest,
    UserProfileUpdateRequest,
)
from app.services.auth import AuthService, Principal

router = APIRouter(prefix="/api/v1/auth", tags=["auth"], route_class=StrictJSONRoute)


def client_ip(request: Request) -> str:
    """取请求来源 IP（仅信任直连地址；反向代理场景由部署层统一还原）。"""

    return request.client.host if request.client else "unknown"


def get_auth_service(request: Request) -> AuthService:
    """按应用状态构造认证 Service（依赖注入入口，便于测试覆盖）。"""

    settings = request.app.state.settings
    database = request.app.state.database
    if not database.configured:
        raise ApiError(503, 50301, "数据库服务暂不可用")
    store = SqlAlchemyAuthStore(database)
    return AuthService(
        settings=settings,
        store=store,
        limiter=request.app.state.rate_limiter,
        revocation=request.app.state.revocation_store,
        verification_channel=request.app.state.verification_channel,
    )


def verify_origin(request: Request) -> None:
    """刷新/登出类 Cookie 端点的 CSRF 来源校验：Origin 存在时必须命中 CORS 白名单。"""

    origin = request.headers.get("origin")
    if origin is None:
        return
    allowed = {item.rstrip("/") for item in request.app.state.settings.cors_origin_list}
    if origin.rstrip("/") not in allowed:
        raise ApiError(403, 40301, "请求来源不被允许")


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        raise ApiError(401, 40101, "未认证或登录状态已过期")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ApiError(401, 40102, "Token 无效")
    return token.strip()


async def get_current_principal(
    service: Annotated[AuthService, Depends(get_auth_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    """标准登录态校验：签名、有效期、撤销标记、token_version、账号状态与会话活跃状态。"""

    return await service.authenticate(_extract_bearer(authorization))


async def get_logout_principal(
    service: Annotated[AuthService, Depends(get_auth_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    """单会话登出允许对已撤销会话重复调用（仍校验签名、有效期与账号状态）。"""

    return await service.authenticate(_extract_bearer(authorization), allow_revoked=True)


async def get_logout_all_principal(
    service: Annotated[AuthService, Depends(get_auth_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    """全部登出允许携带刚失效的 Access Token 重复调用并幂等返回 204。"""

    return await service.authenticate(
        _extract_bearer(authorization),
        allow_revoked=True,
        allow_stale_version=True,
    )


@router.post("/verification-codes", status_code=202)
async def send_verification_code(
    payload: RegisterVerificationCodeRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    result = await service.send_verification_code(payload, client_ip=client_ip(request))
    return success_response(request, result.data, status_code=202, headers=result.headers)


@router.post("/register", status_code=201)
async def register(
    payload: RegisterRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    user_agent = request.headers.get("user-agent")
    result = await service.register(payload, client_ip=client_ip(request), user_agent=user_agent)
    response = success_response(request, result.data, status_code=201, headers=result.headers)
    set_refresh_cookie(response, result.refresh_token, request.app.state.settings)
    return response


@router.post("/login", status_code=200)
async def login(
    payload: LoginRequest,
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    user_agent = request.headers.get("user-agent")
    result = await service.login(payload, client_ip=client_ip(request), user_agent=user_agent)
    response = success_response(request, result.data, status_code=200, headers=result.headers)
    set_refresh_cookie(response, result.refresh_token, request.app.state.settings)
    return response


@router.post("/refresh", status_code=200)
async def refresh(
    request: Request,
    _: Annotated[None, Depends(verify_origin)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    result = await service.refresh(refresh_token, client_ip=client_ip(request))
    response = success_response(request, result.data, status_code=200, headers=result.headers)
    set_refresh_cookie(response, result.refresh_token, request.app.state.settings)
    return response


@router.get("/me", status_code=200)
async def get_me(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    data = await service.me(principal)
    return success_response(request, data, status_code=200)


@router.patch("/me", status_code=200)
async def update_me(
    payload: UserProfileUpdateRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    data = await service.update_me(principal, payload)
    return success_response(request, data, status_code=200)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    _: Annotated[None, Depends(verify_origin)],
    principal: Annotated[Principal, Depends(get_logout_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    await service.logout(principal, refresh_token)
    response = Response(status_code=204)
    clear_refresh_cookie(response)
    return response


@router.post("/logout-all", status_code=204)
async def logout_all(
    request: Request,
    _: Annotated[None, Depends(verify_origin)],
    principal: Annotated[Principal, Depends(get_logout_all_principal)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    await service.logout_all(principal)
    response = Response(status_code=204)
    clear_refresh_cookie(response)
    return response
