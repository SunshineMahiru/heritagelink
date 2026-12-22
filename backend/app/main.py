"""FastAPI 应用入口与工厂。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, health, knowledge, market, works
from app.core.config import Settings, get_settings
from app.core.errors import install_exception_handlers, request_id_middleware
from app.core.idempotency import InMemoryIdempotencyStore, SqlAlchemyIdempotencyStore
from app.core.observability import MetricsRegistry, PrometheusMiddleware
from app.core.rate_limit import build_rate_limiter
from app.core.security import build_revocation_store
from app.db.session import Database
from app.services.verification import StubVerificationChannel

APP_VERSION = "0.1.0"

ALLOWED_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
ALLOWED_HEADERS = ["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    database: Database = app.state.database
    await database.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """按给定配置构建应用实例。"""

    resolved = settings or get_settings()
    app = FastAPI(title="HeritageLink API", version=APP_VERSION, lifespan=lifespan)
    app.state.settings = resolved
    database = Database(resolved.database_url, echo=resolved.database_echo)
    app.state.database = database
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
    return app


app = create_app()
