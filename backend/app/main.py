"""FastAPI 应用入口与工厂。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import health
from app.core.config import Settings, get_settings
from app.db.session import Database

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
    app.state.database = Database(resolved.database_url, echo=resolved.database_echo)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origin_list,
        allow_credentials=True,
        allow_methods=ALLOWED_METHODS,
        allow_headers=ALLOWED_HEADERS,
    )
    app.include_router(health.router)
    return app


app = create_app()
