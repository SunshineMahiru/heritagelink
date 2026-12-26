"""WebSocket 接口路由与连接处理（P3-11，接口规范第 12 节）。

握手鉴权只接受一次性票据：
- 推荐 ``?ticket=<one_time_ticket>``；
- 或自定义子协议 ``Sec-WebSocket-Protocol: heritage-link.v1, bearer.<ticket>``，服务端仅回选 ``heritage-link.v1``；
- 不接受长期 Access Token。握手失败关闭码 4401（票据无效）、4403（无对象权限）、1011（内部错误）。
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import HTTPConnection

from app.api.auth import get_current_principal
from app.core.errors import ApiError, StrictJSONRoute, success_response
from app.db.session import Database
from app.services.auth import Principal
from app.services.ws_events import (
    EventBus,
    ProgressSnapshot,
    WsEventPublisher,
    publish_snapshot,
)
from app.services.ws_tickets import (
    SessionLookup,
    SqlAlchemyWsLookup,
    WsTicketService,
)

logger = logging.getLogger("heritagelink.ws")

router = APIRouter(tags=["ws"], route_class=StrictJSONRoute)


class WsTicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_type: Literal["agent_session", "analysis_task"]
    resource_id: int = Field(ge=1)


@dataclass
class WsHub:
    ticket_service: WsTicketService
    publisher: WsEventPublisher
    lookup: SessionLookup

    @property
    def bus(self) -> EventBus:
        return self.publisher.bus


def get_ws_hub(connection: HTTPConnection) -> WsHub:
    """同时供 HTTP 票据接口与 WebSocket 握手复用。

    注意：WebSocket 路由的依赖注入不能注入 ``Request``（FastAPI 会以缺少参数调用导致 500），
    因此使用同时覆盖 HTTP 与 WebSocket 作用域的 ``HTTPConnection``，从 ``connection.app`` 取状态。
    """

    app = connection.app
    database: Database = app.state.database
    lookup = getattr(app.state, "ws_lookup", None)
    if lookup is None:
        if not database.configured:
            raise ApiError(503, 50301, "数据库服务暂不可用")
        lookup = SqlAlchemyWsLookup(database)
    ticket_service = WsTicketService(
        app.state.ws_ticket_store,
        lookup,
        app_base_url=app.state.settings.app_base_url,
    )
    return WsHub(ticket_service=ticket_service, publisher=app.state.ws_publisher, lookup=lookup)


@router.post("/api/v1/ws/tickets", status_code=200)
async def create_ws_ticket(
    payload: WsTicketRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)] = ...,
    hub: Annotated[WsHub, Depends(get_ws_hub)] = ...,
) -> Any:
    data = await hub.ticket_service.create_ticket(
        principal, channel_type=payload.channel_type, resource_id=payload.resource_id
    )
    return success_response(request, data, status_code=200)


def _extract_ticket(websocket: WebSocket) -> tuple[str | None, bool]:
    """返回 (票据, 是否使用自定义子协议)。"""

    query_ticket = websocket.query_params.get("ticket")
    if query_ticket:
        return query_ticket, False
    protocols = [
        item.strip() for item in websocket.headers.get("sec-websocket-protocol", "").split(",") if item.strip()
    ]
    bearer_ticket = next((item[len("bearer.") :] for item in protocols if item.startswith("bearer.")), None)
    if bearer_ticket:
        if "heritage-link.v1" not in protocols:
            return None, True
        return bearer_ticket, True
    return None, False


def _parse_after_sequence(websocket: WebSocket) -> int:
    raw = websocket.query_params.get("after_sequence", "0").strip()
    if raw.isdigit():
        return int(raw)
    return 0


async def _load_snapshot(hub: WsHub, *, channel_type: str, resource_id: int) -> ProgressSnapshot | None:
    if channel_type == "agent_session":
        brief = await hub.lookup.get_session(resource_id)
        if brief is None:
            return None
        return ProgressSnapshot(
            session_id=brief.id,
            task_id=brief.task_id,
            status=brief.status,
            phase=brief.phase,
            current_step=brief.current_step or "处理中",
            progress=brief.progress,
            total_tokens=brief.total_tokens,
            total_latency=brief.total_latency,
        )
    task = await hub.lookup.get_task(resource_id)
    if task is None:
        return None
    status = "completed" if task.status == "succeeded" else "failed" if task.status == "failed" else "active"
    return ProgressSnapshot(
        session_id=task.session_id or task.work_id or task.id,
        task_id=task.id,
        status=status,
        phase=task.phase,
        current_step=task.current_step or "处理中",
        progress=task.progress,
    )


async def _serve_ws(websocket: WebSocket, hub: WsHub, *, channel_type: str, resource_id: int, channel: str) -> None:
    ticket, via_subprotocol = _extract_ticket(websocket)
    selected_protocol = "heritage-link.v1" if via_subprotocol else None
    try:
        await websocket.accept(subprotocol=selected_protocol)
    except Exception:  # noqa: BLE001 - 握手已被客户端取消
        return
    if not ticket:
        await websocket.close(code=4401)
        return
    try:
        record = await hub.ticket_service.consume_ticket(ticket)
    except Exception:  # noqa: BLE001 - 票据存储不可用按未认证处理
        await websocket.close(code=1011)
        return
    if record is None:
        await websocket.close(code=4401)
        return
    if not hub.ticket_service.check_binding(record, channel_type=channel_type, resource_id=resource_id):
        await websocket.close(code=4403)
        return

    after_sequence = _parse_after_sequence(websocket)
    last_sent = 0
    receive_task: asyncio.Task[None] | None = None
    try:
        async with hub.bus.subscribe(channel) as stream:
            oldest = await hub.bus.oldest_sequence(channel)
            need_snapshot = after_sequence > 0 and (oldest is None or oldest > after_sequence + 1)
            if oldest is not None and oldest > after_sequence + 1:
                need_snapshot = True
            if need_snapshot:
                snapshot = await _load_snapshot(hub, channel_type=channel_type, resource_id=resource_id)
                if snapshot is not None:
                    event = await publish_snapshot(hub.publisher, snapshot)
                    await websocket.send_text(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
                    last_sent = int(event["sequence"])
                    replay: list[dict[str, Any]] = []
                else:
                    replay = []
            else:
                replay = await hub.bus.read_after(channel, after_sequence)
            for event in replay:
                sequence = int(event.get("sequence", 0))
                if sequence <= last_sent:
                    continue
                await websocket.send_text(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
                last_sent = sequence

            async def wait_disconnect() -> None:
                try:
                    while True:
                        message = await websocket.receive()
                        if message.get("type") == "websocket.disconnect":
                            return
                except WebSocketDisconnect:
                    return
                except Exception:  # noqa: BLE001 - 连接断开或协议错误
                    return

            receive_task = asyncio.create_task(wait_disconnect())
            while True:
                getter = asyncio.create_task(stream.__anext__())
                done, _ = await asyncio.wait({getter, receive_task}, return_when=asyncio.FIRST_COMPLETED)
                if receive_task in done:
                    getter.cancel()
                    break
                try:
                    event = getter.result()
                except StopAsyncIteration:
                    break
                sequence = int(event.get("sequence", 0))
                if sequence <= last_sent:
                    continue
                await websocket.send_text(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
                last_sent = sequence
    except WebSocketDisconnect:
        return
    except Exception:  # noqa: BLE001 - 服务端内部错误统一 1011 关闭
        logger.exception("websocket_error", extra={"session_id": resource_id, "channel": channel})
        try:
            await websocket.close(code=1011)
        except Exception:  # noqa: BLE001
            pass
    finally:
        if receive_task is not None:
            receive_task.cancel()
            try:
                await receive_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass


@router.websocket("/api/v1/ws/agent/{session_id}")
async def websocket_agent(
    websocket: WebSocket,
    session_id: int,
    hub: Annotated[WsHub, Depends(get_ws_hub)],
) -> None:
    await _serve_ws(websocket, hub, channel_type="agent_session", resource_id=session_id, channel=f"agent:{session_id}")


@router.websocket("/api/v1/ws/tasks/{task_id}")
async def websocket_task(
    websocket: WebSocket,
    task_id: int,
    hub: Annotated[WsHub, Depends(get_ws_hub)],
) -> None:
    await _serve_ws(websocket, hub, channel_type="analysis_task", resource_id=task_id, channel=f"task:{task_id}")
