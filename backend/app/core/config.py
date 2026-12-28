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
    # 多供应商（P3-32）：非空时优先于 LLM_BASE_URL 等单供应商变量；预算默认关闭，付费方案启用前须打开。
    llm_providers_json: str | None = None
    llm_budget_enabled: bool = False
    llm_session_token_limit: int = 20000
    llm_session_cost_limit: str = "0.05"
    llm_user_daily_token_limit: int = 100000
    llm_user_daily_cost_limit: str = "1.00"
    llm_global_daily_cost_limit: str = "100.00"

    # 跨会话偏好记忆（90+）：从本人最近文案/定价/作品记录聚合只读偏好注入通用对话；
    # 仅当前用户可见，设为 false 可整体关闭。
    agent_preference_memory_enabled: bool = True

    # 模型推理服务（P3-26）：Worker/智能体调用内部推理服务，只返回结构化预测。
    inference_base_url: str | None = None
    inference_timeout_seconds: float = 25.0
    inference_api_token: str | None = None

    # Worker 指标暴露（D-1）：独立 Worker 进程不提供业务 HTTP，仅监听 /metrics 供 Prometheus 抓取；
    # 设为 0 可关闭（本地临时运行或端口冲突时使用）。
    worker_metrics_host: str = "0.0.0.0"
    worker_metrics_port: int = 9100

    # 知识库 Embedding 服务（P2-11）：POST /embed，未配置时知识检索降级关键词模式。
    embedding_base_url: str | None = None
    embedding_timeout_seconds: float = 10.0
    embedding_api_token: str | None = None
    embedding_dimension: int = 768
    embedding_model_name: str = "bge-base-zh-v1.5"

    # 对象存储与图片上传（P3-03）：开发默认本地目录，部署切换 MinIO/S3。
    storage_backend: Literal["local", "s3"] = "local"
    upload_dir: str | None = None
    file_signing_secret: str | None = None
    signed_url_ttl_seconds: int = 3600
    max_upload_bytes: int = 1024 * 1024
    upload_expire_hours: int = 24
    minio_endpoint: str | None = None
    minio_access_key: str | None = None
    minio_secret_key: str | None = None
    minio_secure: bool = False
    minio_work_bucket: str = "heritage-works"
    minio_derived_bucket: str = "heritage-derived"
    minio_knowledge_bucket: str = "heritage-knowledge"

    # 认证与安全（P3-02）：JWT 双令牌、Refresh Cookie、限流与撤销标记。
    # 开发默认 HS256 + 本机 .env 密钥；生产强制 RS256 密钥文件与 Redis。
    jwt_algorithm: Literal["HS256", "RS256"] = "HS256"
    jwt_issuer: str = "heritagelink-api"
    jwt_audience: str = "heritagelink-web"
    jwt_secret_key: str | None = None
    jwt_private_key_path: str | None = None
    jwt_public_key_path: str | None = None
    jwt_access_ttl_seconds: int = 900
    jwt_leeway_seconds: int = 30
    refresh_sliding_ttl_seconds: int = 7 * 24 * 3600
    refresh_absolute_ttl_seconds: int = 30 * 24 * 3600
    redis_url: str | None = None
    # 验证码发送：stub 为开发/测试用非生产随机测试桩（生产禁止）；gateway 为真实短信/邮件网关占位。
    verification_code_provider: Literal["stub", "gateway"] = "stub"
    verification_code_ttl_seconds: int = 300
    verification_code_resend_seconds: int = 60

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

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if not value.startswith(("redis://", "rediss://")):
            raise ValueError("REDIS_URL 必须以 redis:// 或 rediss:// 开头")
        return value

    @field_validator(
        "jwt_secret_key",
        "jwt_private_key_path",
        "jwt_public_key_path",
        "file_signing_secret",
        "upload_dir",
        "minio_endpoint",
        "minio_access_key",
        "minio_secret_key",
        "inference_base_url",
        "inference_api_token",
    )
    @classmethod
    def strip_optional_secret(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("jwt_access_ttl_seconds", "refresh_sliding_ttl_seconds", "refresh_absolute_ttl_seconds")
    @classmethod
    def validate_positive_ttl(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("令牌有效期必须为正整数秒")
        return value

    @field_validator("worker_metrics_port")
    @classmethod
    def validate_worker_metrics_port(cls, value: int) -> int:
        if not 0 <= value <= 65535:
            raise ValueError("WORKER_METRICS_PORT 必须在 0~65535 之间（0 表示关闭）")
        return value

    @model_validator(mode="after")
    def validate_token_lifetimes(self) -> "Settings":
        if self.refresh_sliding_ttl_seconds > self.refresh_absolute_ttl_seconds:
            raise ValueError("REFRESH 滑动有效期不能大于绝对有效期")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [item for item in self.cors_origins.split(",") if item]

    @property
    def resolved_upload_dir(self) -> Path:
        return Path(self.upload_dir) if self.upload_dir else BACKEND_DIR / "var" / "uploads"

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
        if self.jwt_algorithm != "RS256":
            raise ValueError("生产环境 JWT_ALGORITHM 必须为 RS256")
        if not self.jwt_private_key_path or not self.jwt_public_key_path:
            raise ValueError("生产环境必须配置 JWT_PRIVATE_KEY_PATH 与 JWT_PUBLIC_KEY_PATH")
        if not self.redis_url:
            raise ValueError("生产环境必须配置 REDIS_URL")
        if not self.file_signing_secret:
            raise ValueError("生产环境必须配置 FILE_SIGNING_SECRET，禁止回退到开发默认签名密钥")
        if self.verification_code_provider != "gateway":
            raise ValueError("生产环境禁止使用验证码测试桩 VERIFICATION_CODE_PROVIDER=stub")
        return self


@lru_cache
def get_settings() -> Settings:
    """返回进程级配置单例。"""

    return Settings()
