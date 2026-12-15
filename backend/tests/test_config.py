"""配置模块与数据库连接管理测试。"""

import asyncio

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.db.session import Database, normalize_database_url


def test_development_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_env == "development"
    assert settings.cors_origin_list == ["http://localhost:5173"]
    assert settings.database_url is None


def test_cors_origins_accept_comma_separated_values() -> None:
    settings = Settings(
        _env_file=None,
        app_env="test",
        cors_origins="http://localhost:5173, https://heritagelink.example.com/",
    )
    assert settings.cors_origin_list == ["http://localhost:5173", "https://heritagelink.example.com"]


def test_cors_origins_reject_wildcard() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="test", cors_origins="*")


def test_unknown_timezone_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="test", app_timezone="Mars/Olympus")


def test_non_postgres_database_url_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="test", database_url="sqlite:///./dev.db")


def test_production_requires_explicit_secure_settings() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production")

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            app_base_url="https://api.heritagelink.example.com",
            cors_origins="http://heritagelink.example.com",
            database_url="postgresql+psycopg://user:pass@db:5432/heritagelink",
        )

    settings = Settings(
        _env_file=None,
        app_env="production",
        app_base_url="https://api.heritagelink.example.com",
        cors_origins="https://heritagelink.example.com",
        database_url="postgresql+psycopg://user:pass@db:5432/heritagelink",
    )
    assert settings.app_env == "production"


def test_normalize_database_url() -> None:
    assert normalize_database_url("postgresql://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert normalize_database_url("postgresql+psycopg://u:p@host/db") == "postgresql+psycopg://u:p@host/db"


def test_database_without_url_is_not_configured() -> None:
    database = Database(None)
    assert not database.configured
    with pytest.raises(RuntimeError):
        _ = database.engine
    with pytest.raises(RuntimeError):
        asyncio.run(database.ping())
    asyncio.run(database.dispose())
