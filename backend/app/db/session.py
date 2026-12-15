"""异步数据库引擎与会话管理。

未配置 ``DATABASE_URL`` 时不创建引擎，便于在无数据库的本地环境中
导入应用与运行单元测试；就绪检查会如实报告未配置。
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine


def normalize_database_url(url: str) -> str:
    """将 PostgreSQL 连接串统一为 psycopg 异步驱动格式。"""

    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class Database:
    """按配置持有异步引擎与会话工厂。"""

    def __init__(self, url: str | None, *, echo: bool = False) -> None:
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None
        if url:
            self._engine = create_async_engine(
                normalize_database_url(url),
                echo=echo,
                pool_pre_ping=True,
            )
            self._session_factory = async_sessionmaker(self._engine, expire_on_commit=False)

    @property
    def configured(self) -> bool:
        return self._engine is not None

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            raise RuntimeError("数据库未配置，请先设置 DATABASE_URL")
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self._session_factory is None:
            raise RuntimeError("数据库未配置，请先设置 DATABASE_URL")
        return self._session_factory

    async def ping(self) -> None:
        """执行一次最小查询，验证数据库连接可用。"""

        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
