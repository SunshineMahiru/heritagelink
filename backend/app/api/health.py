"""健康检查接口：存活、就绪与依赖状态。"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.core.observability import MetricsRegistry
from app.db.session import Database

router = APIRouter(tags=["health"])


@router.get("/health/live")
@router.get("/api/v1/health/live")
async def health_live() -> dict[str, str]:
    """存活探针：进程事件循环可响应即返回 ok，不依赖外部服务。

    根路径供容器健康检查直连后端；`/api/v1/health/live` 走现有 `/api/` 反向代理，
    公网探针无需改动 nginx 配置即可拿到 JSON。
    """

    return {"status": "ok"}


@router.get("/health/ready")
@router.get("/api/v1/health/ready")
async def health_ready(request: Request) -> JSONResponse:
    """就绪探针：数据库可达且可执行查询才返回 200。"""

    database: Database = request.app.state.database
    if not database.configured:
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "checks": {"database": "not_configured"}},
        )
    try:
        await database.ping()
    except Exception:  # noqa: BLE001 - 任意连接/查询失败都表示未就绪，不向探针暴露凭证细节
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "checks": {"database": "unreachable"}},
        )
    return JSONResponse(status_code=200, content={"status": "ok", "checks": {"database": "ok"}})


@router.get("/metrics")
async def metrics(request: Request) -> PlainTextResponse:
    """Prometheus 抓取端点（P3-13）：HTTP 请求与 LLM 调用观测指标。"""

    registry: MetricsRegistry = request.app.state.metrics
    return PlainTextResponse(registry.render(), media_type="text/plain; version=0.0.4")
