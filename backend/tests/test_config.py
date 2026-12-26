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

    production_kwargs = {
        "app_env": "production",
        "app_base_url": "https://api.heritagelink.example.com",
        "cors_origins": "https://heritagelink.example.com",
        "database_url": "postgresql+psycopg://user:pass@db:5432/heritagelink",
        "jwt_algorithm": "RS256",
        "jwt_private_key_path": "/run/secrets/jwt-private.pem",
        "jwt_public_key_path": "/run/secrets/jwt-public.pem",
        "redis_url": "redis://redis:6379/0",
        "verification_code_provider": "gateway",
        "file_signing_secret": "prod-file-signing-secret",
    }
    # 缺少生产认证配置时一律拒绝
    for missing_key in (
        "jwt_algorithm",
        "jwt_private_key_path",
        "jwt_public_key_path",
        "redis_url",
        "verification_code_provider",
        "file_signing_secret",
    ):
        incomplete = {k: v for k, v in production_kwargs.items() if k != missing_key}
        if missing_key == "jwt_algorithm":
            incomplete["jwt_algorithm"] = "HS256"
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **incomplete)

    settings = Settings(_env_file=None, **production_kwargs)
    assert settings.app_env == "production"

    # 生产环境禁止使用验证码测试桩
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**production_kwargs, "verification_code_provider": "stub"})

    # 生产环境禁止缺省回退到开发文件签名常量（IL6580）
    with pytest.raises(ValidationError, match="FILE_SIGNING_SECRET"):
        Settings(_env_file=None, **{k: v for k, v in production_kwargs.items() if k != "file_signing_secret"})


def test_auth_settings_validation() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="test", redis_url="http://localhost:6379/0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="test", refresh_sliding_ttl_seconds=200, refresh_absolute_ttl_seconds=100)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="test", jwt_access_ttl_seconds=0)
    settings = Settings(_env_file=None, app_env="test", redis_url="redis://localhost:6379/0")
    assert settings.redis_url == "redis://localhost:6379/0"
    assert settings.verification_code_provider == "stub"
    assert not hasattr(settings, "verification_code_stub")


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
