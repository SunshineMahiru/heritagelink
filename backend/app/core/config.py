"""配置与启动期校验。

配置全部来自环境变量或 ``.env``；开发/测试环境提供本地默认值，
生产环境要求显式注入公网 HTTPS 地址、CORS 白名单与数据库连接串。
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """后端运行配置。"""

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_base_url: str = "http://localhost:8000"
    cors_origins: str = "http://localhost:5173"
    app_timezone: str = "Asia/Shanghai"
    database_url: str | None = None
    database_echo: bool = False

    # 大模型网关（P3-32）：统一 OpenAI 兼容端点；主模型 + 备用模型由环境变量配置。
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_text_model: str | None = None
    llm_text_fallback: str | None = None
    llm_vl_model: str | None = None
    llm_vl_fallback: str | None = None
    llm_timeout_seconds: float = 30.0
    llm_max_attempts: int = 3
    # 智谱 GLM 思考模式开关为厂商特有参数；切换其他供应商时置 false，避免发送不支持的字段。
    llm_thinking_disabled: bool = True

    @field_validator("app_base_url")
    @classmethod
    def validate_app_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("APP_BASE_URL 必须以 http:// 或 https:// 开头")
        return value

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        origins = [item.strip().rstrip("/") for item in value.split(",") if item.strip()]
        if not origins:
            raise ValueError("CORS_ORIGINS 至少需要配置一个来源")
        for origin in origins:
            if origin == "*":
                raise ValueError("CORS_ORIGINS 不允许通配符 *")
            if not origin.startswith(("http://", "https://")) or any(ch.isspace() for ch in origin):
                raise ValueError(f"CORS 来源不合法：{origin}")
        return ",".join(origins)

    @field_validator("app_timezone")
    @classmethod
    def validate_app_timezone(cls, value: str) -> str:
        value = value.strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"未知时区：{value}") from exc
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if not value.startswith(("postgresql+psycopg://", "postgresql://")):
            raise ValueError("DATABASE_URL 仅支持 PostgreSQL 连接串（postgresql+psycopg://）")
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [item for item in self.cors_origins.split(",") if item]

    @model_validator(mode="after")
    def validate_production(self) -> "Settings":
        if self.app_env != "production":
            return self
        if not self.app_base_url.startswith("https://") or "localhost" in self.app_base_url:
            raise ValueError("生产环境 APP_BASE_URL 必须为可公网访问的 HTTPS 地址")
        for origin in self.cors_origin_list:
            if not origin.startswith("https://") or "localhost" in origin:
                raise ValueError("生产环境 CORS_ORIGINS 必须为 HTTPS 来源且不能包含 localhost")
        if not self.database_url:
            raise ValueError("生产环境必须配置 DATABASE_URL")
        return self


@lru_cache
def get_settings() -> Settings:
    """返回进程级配置单例。"""

    return Settings()
