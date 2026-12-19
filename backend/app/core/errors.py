"""统一响应格式、业务异常与 FastAPI 异常映射（接口规范 1.4 / 1.5）。

- 成功响应：``{"code": 0, "message": "success", "data": ..., "request_id": ...}``；
- 错误响应：``{"code": ..., "message": ..., "detail": ..., "errors": [...], "request_id": ...}``；
- ``RequestValidationError`` 统一映射为 HTTP 400 + 40001（JSON 解析失败为 40002），
  不向客户端暴露 FastAPI 默认 422 结构或 ``ctx`` 中可能包含的敏感输入。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from app.core.security import AuthConfigurationError, TokenDecodeError

_MESSAGE_BY_ERROR_TYPE = {
    "missing": "字段必填",
    "extra_forbidden": "不允许的字段",
    "string_type": "必须为字符串",
    "string_too_short": "长度不足",
    "string_too_long": "长度超过限制",
    "string_pattern_mismatch": "格式不正确",
    "literal_error": "取值不在允许范围",
    "int_type": "必须为整数",
    "int_parsing": "必须为整数",
    "integer_type": "必须为整数",
    "greater_than": "数值超出允许范围",
    "greater_than_equal": "数值小于允许下限",
    "less_than_equal": "数值超过允许上限",
    "list_type": "必须为数组",
    "too_short": "数量不足",
    "too_long": "数量超过限制",
    "bool_type": "必须为布尔值",
    "json_invalid": "JSON 格式错误",
    "value_error": "参数不合法",
    "enum": "取值不在允许范围",
    "union_tag_invalid": "角色取值不合法",
    "union_tag_not_found": "缺少角色字段",
}

_ROUTE_PREFIXES = {"body", "query", "path", "header", "cookie"}


class ApiError(Exception):
    """业务异常：携带 HTTP 状态码、稳定错误码、用户可读消息与可选附加头。"""

    def __init__(
        self,
        status_code: int,
        code: int,
        message: str,
        *,
        detail: str | None = None,
        errors: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
        clear_cookies: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail
        self.errors = errors or []
        self.headers = headers or {}
        self.clear_cookies = clear_cookies


def request_id_of(request: Request) -> str:
    """取当前请求的请求 ID；中间件未生效时兜底生成。"""

    request_id = getattr(request.state, "request_id", None)
    if request_id:
        return str(request_id)
    return uuid.uuid4().hex


def error_response(
    request: Request,
    status_code: int,
    code: int,
    message: str,
    *,
    detail: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """构造统一错误响应。``errors`` 字段始终存在（非字段错误为空数组）。"""

    body: dict[str, Any] = {
        "code": code,
        "message": message,
        "errors": errors or [],
        "request_id": request_id_of(request),
    }
    if detail is not None:
        body["detail"] = detail
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def success_response(
    request: Request,
    data: Any,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """构造统一成功响应（200/201/202）。"""

    body = {"code": 0, "message": "success", "data": data, "request_id": request_id_of(request)}
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def _format_field(loc: tuple[Any, ...] | list[Any]) -> str:
    parts = [str(item) for item in loc]
    if not parts:
        return "body"
    root = parts[0] if parts[0] in _ROUTE_PREFIXES else "body"
    rest = parts[1:] if parts[0] in _ROUTE_PREFIXES else parts
    if root == "cookie":
        root = "header"
    field = root
    for item in rest:
        if item.isdigit():
            field += f"[{item}]"
        else:
            field += f".{item}"
    return field


def _validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    for raw in exc.errors():
        error_type = str(raw.get("type", "value_error"))
        if error_type == "value_error":
            # 仅保留本项目校验器写入的中文提示，不透传 ctx 等可能包含输入原值的字段。
            raw_message = str(raw.get("msg", ""))
            message = raw_message.removeprefix("Value error, ") or "参数不合法"
        else:
            message = _MESSAGE_BY_ERROR_TYPE.get(error_type, "参数不合法")
        errors.append(
            {
                "field": _format_field(raw.get("loc", ())),
                "code": error_type,
                "message": message,
            }
        )
    return errors


async def request_id_middleware(request: Request, call_next: Any) -> Response:
    """为每个请求分配或沿用 ``X-Request-ID``，并写入响应头。"""

    incoming = (request.headers.get("X-Request-ID") or "").strip()
    request_id = incoming if 0 < len(incoming) <= 64 else uuid.uuid4().hex
    request.state.request_id = request_id
    response: Response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复的 JSON 键：{key}")
        result[key] = value
    return result


class StrictJSONRoute(APIRoute):
    """严格的 JSON 请求体解析：拒绝重复键，并把解析失败统一映射为 40002。"""

    def get_route_handler(self):
        original_handler = super().get_route_handler()

        async def handler(request: Request) -> Response:
            content_type = request.headers.get("content-type", "")
            if request.method in {"POST", "PUT", "PATCH"} and "json" in content_type.lower():
                body = await request.body()
                if body:
                    try:
                        json.loads(body, object_pairs_hook=_reject_duplicate_keys)
                    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                        raise ApiError(400, 40002, "JSON 请求格式错误") from None
            return await original_handler(request)

        return handler


def install_exception_handlers(app: FastAPI) -> None:
    """注册统一异常处理器。"""

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        response = error_response(
            request,
            exc.status_code,
            exc.code,
            exc.message,
            detail=exc.detail,
            errors=exc.errors,
            headers=exc.headers,
        )
        if exc.clear_cookies:
            from app.core.security import clear_refresh_cookie

            clear_refresh_cookie(response)
        return response

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = _validation_errors(exc)
        if any(error["code"] == "json_invalid" for error in errors):
            return error_response(request, 400, 40002, "JSON 请求格式错误", errors=errors)
        return error_response(
            request,
            400,
            40001,
            "参数校验失败",
            detail=f"请求包含 {len(errors)} 个字段错误",
            errors=errors,
        )

    @app.exception_handler(TokenDecodeError)
    async def handle_token_error(request: Request, exc: TokenDecodeError) -> JSONResponse:
        return error_response(request, 401, exc.code, exc.message)

    @app.exception_handler(AuthConfigurationError)
    async def handle_auth_config_error(request: Request, exc: AuthConfigurationError) -> JSONResponse:
        return error_response(request, 503, 50301, "认证服务暂不可用")

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        return error_response(request, 503, 50301, "数据库服务暂不可用")

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            return error_response(request, 404, 40401, "资源不存在")
        if exc.status_code == 405:
            return error_response(request, 405, 40001, "请求方法不允许")
        return error_response(request, exc.status_code, 50001 if exc.status_code >= 500 else 40001, str(exc.detail))
