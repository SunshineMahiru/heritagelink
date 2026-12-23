"""FastAPI 应用入口与工厂。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agent.bootstrap import build_agent_stack
from app.api import agent, analysis, auth, files, health, knowledge, market, publish, works, ws
from app.core.config import Settings, get_settings
from app.core.errors import install_exception_handlers, request_id_middleware
from app.core.idempotency import InMemoryIdempotencyStore, SqlAlchemyIdempotencyStore
from app.core.observability import MetricsRegistry, PrometheusMiddleware
from app.core.rate_limit import build_rate_limiter
from app.core.security import build_revocation_store
from app.db.session import Database
from app.services.verification import StubVerificationChannel
from app.services.ws_events import WsEventPublisher, build_event_bus
from app.services.ws_tickets import SqlAlchemyWsLookup, build_ticket_store
from app.storage.objects import build_object_storage

APP_VERSION = "0.1.0"

ALLOWED_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
ALLOWED_HEADERS = ["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    stack = getattr(app.state, "agent_stack", None)
    if stack is not None and stack.task_queue is not None:
        try:
            await stack.task_queue.close()
        except Exception:  # noqa: BLE001 - 关闭阶段忽略连接清理异常
            pass
    database: Database = app.state.database
    await database.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """按给定配置构建应用实例。"""

    resolved = settings or get_settings()
    app = FastAPI(title="HeritageLink API", version=APP_VERSION, lifespan=lifespan)
    app.state.settings = resolved
    database = Database(resolved.database_url, echo=resolved.database_echo)
    app.state.database = database
    app.state.object_storage = build_object_storage(resolved)
    app.state.ws_bus = build_event_bus(resolved)
    app.state.ws_publisher = WsEventPublisher(app.state.ws_bus)
    app.state.ws_ticket_store = build_ticket_store(resolved.redis_url)
    app.state.ws_lookup = SqlAlchemyWsLookup(database) if database.configured else None
    app.state.agent_stack = None
    app.state.agent_service = None
    app.state.analysis_service = None
    if database.configured:
        stack = build_agent_stack(
            settings=resolved,
            database=database,
            storage=app.state.object_storage,
            publisher=app.state.ws_publisher,
        )
        app.state.agent_stack = stack
        app.state.agent_service = stack.agent_service
        app.state.agent_store = stack.store
        app.state.analysis_service = stack.analysis_service
        app.state.task_queue = stack.task_queue
    app.state.agent_stack = None
    app.state.agent_service = None
    app.state.analysis_service = None
    if database.configured:
        stack = build_agent_stack(
            settings=resolved,
            database=database,
            storage=app.state.object_storage,
            publisher=app.state.ws_publisher,
        )
        app.state.agent_stack = stack
        app.state.agent_service = stack.agent_service
        app.state.agent_store = stack.store
        app.state.analysis_service = stack.analysis_service
        app.state.task_queue = stack.task_queue
    app.state.rate_limiter = build_rate_limiter(resolved)
    app.state.revocation_store = build_revocation_store(resolved)
    app.state.verification_channel = (
        StubVerificationChannel() if resolved.verification_code_provider == "stub" else None
    )
    app.state.metrics = MetricsRegistry()
    app.state.idempotency_store = (
        SqlAlchemyIdempotencyStore(database) if database.configured else InMemoryIdempotencyStore()
    )
    app.middleware("http")(request_id_middleware)
    app.add_middleware(PrometheusMiddleware, registry=app.state.metrics)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origin_list,
        allow_credentials=True,
        allow_methods=ALLOWED_METHODS,
        allow_headers=ALLOWED_HEADERS,
        expose_headers=[
            "X-Request-ID",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
            "Retry-After",
        ],
    )
    install_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(works.router)
    app.include_router(market.router)
    app.include_router(knowledge.router)
    app.include_router(files.router)
    app.include_router(publish.router)
    app.include_router(ws.router)
    app.include_router(agent.router)
    app.include_router(analysis.router)
    return app


app = create_app()
