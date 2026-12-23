"""通知接口路由（P3-29，接口规范 8.1~8.2）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.auth import get_current_principal
from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.db.notification_store import SqlAlchemyNotificationStore
from app.services.auth import Principal
from app.services.notifications import NotificationService

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"], route_class=StrictJSONRoute)


def get_notification_service(request: Request) -> NotificationService:
    database = request.app.state.database
    if not database.configured:
        raise ApiError(503, 50301, "数据库服务暂不可用")
    return NotificationService(SqlAlchemyNotificationStore(database))


@router.get("", status_code=200)
async def list_notifications(
    request: Request,
    is_read: Annotated[str | None, Query()] = None,
    type: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[NotificationService, Depends(get_notification_service)] = ...,
) -> Response:
    data = await service.list_notifications(
        principal, is_read=is_read, notification_type=type, page=page, page_size=page_size
    )
    return success_response(request, data, status_code=200)


@router.put("/{notification_id}/read", status_code=200)
async def mark_notification_read(
    notification_id: int,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    service: Annotated[NotificationService, Depends(get_notification_service)] = ...,
) -> Response:
    data = await service.mark_read(principal, notification_id)
    return success_response(request, data, status_code=200)
