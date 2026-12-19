"""认证安全原语（P3-02）：密码哈希、JWT 双令牌、Refresh Token 与 Cookie。

- Access Token：短时效 JWT，载荷含 ``sub/sid/jti/role/token_version/iat/exp/iss/aud``；
- Refresh Token：高熵随机串，仅通过 ``Secure + HttpOnly + SameSite=Strict`` Cookie 传递，
  数据库只保存其 SHA-256 哈希；
- 撤销标记：登出后把当前 Access Token 的 ``jti`` 写入短期撤销存储（Redis 或单进程内存）。

本模块不访问数据库；数据库读写由 ``app/services/auth.py`` 与存储实现负责。
"""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Response

from app.core.config import Settings

ACCESS_TOKEN_USE = "access"
REFRESH_COOKIE_NAME = "hl_refresh_token"
# Cookie 仅发送到刷新与登出接口（RFC 6265 路径匹配：/logout-all 不匹配 /logout，需单独列出）。
REFRESH_COOKIE_PATHS: tuple[str, ...] = (
    "/api/v1/auth/refresh",
    "/api/v1/auth/logout",
    "/api/v1/auth/logout-all",
)
ALLOWED_JWT_ALGORITHMS = frozenset({"HS256", "RS256"})
VALID_ROLES = frozenset({"admin", "inheritor", "buyer"})

# Argon2id 参数使用 argon2-cffi 推荐默认值（RFC 9106 / OWASP 兼容），不落库明文。
_password_hasher = PasswordHasher()
# 未知账号登录时也执行一次哈希校验，降低通过响应时间枚举账号的可能性。
_DUMMY_PASSWORD_HASH = _password_hasher.hash("heritagelink-dummy-password-0")


class AuthConfigurationError(RuntimeError):
    """认证配置缺失或不合法（由 API 层映射为 50301 / 50001，不向客户端暴露细节）。"""


class TokenDecodeError(Exception):
    """Access Token 校验失败，``code`` 为接口错误码（40101 或 40102）。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class AccessToken:
    """一次签发得到的 Access Token 与其元数据。"""

    token: str
    jti: str
    issued_at: datetime
    expires_at: datetime
    expires_in: int


@dataclass(frozen=True)
class AccessClaims:
    """已验签的 Access Token 载荷。"""

    user_id: int
    sid: str
    jti: str
    role: str
    token_version: int
    issued_at: datetime
    expires_at: datetime


def hash_password(password: str) -> str:
    """使用 Argon2id 生成密码哈希。"""

    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """校验密码与哈希是否匹配；任何异常都按不匹配处理。"""

    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_dummy_password(password: str) -> None:
    """在账号不存在时执行一次等价耗时的校验，避免时间侧信道。"""

    verify_password(_DUMMY_PASSWORD_HASH, password)


def sha256_hex(value: str) -> str:
    """计算字符串的 SHA-256 十六进制摘要（Refresh Token / 验证码只存摘要）。"""

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_refresh_token() -> str:
    """生成高熵 Refresh Token（48 字节随机源的 URL-safe 字符串）。"""

    return secrets.token_urlsafe(48)


def _jwt_key(settings: Settings, *, for_signing: bool) -> str:
    if settings.jwt_algorithm not in ALLOWED_JWT_ALGORITHMS:
        raise AuthConfigurationError(f"不支持的 JWT 算法：{settings.jwt_algorithm}")
    if settings.jwt_algorithm == "HS256":
        if not settings.jwt_secret_key:
            raise AuthConfigurationError("缺少 JWT_SECRET_KEY，无法签发或校验 Access Token")
        return settings.jwt_secret_key
    key_path = settings.jwt_private_key_path if for_signing else settings.jwt_public_key_path
    if not key_path:
        raise AuthConfigurationError("缺少 JWT 密钥文件路径配置")
    try:
        return Path(key_path).read_text(encoding="utf-8")
    except OSError as exc:
        raise AuthConfigurationError("JWT 密钥文件不可读") from exc


def create_access_token(
    settings: Settings,
    *,
    user_id: int,
    sid: str,
    role: str,
    token_version: int,
    now: datetime | None = None,
) -> AccessToken:
    """签发短时效 Access Token。"""

    issued_at = (now or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    expires_at = issued_at + timedelta(seconds=settings.jwt_access_ttl_seconds)
    jti = uuid.uuid4().hex
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "sid": sid,
        "jti": jti,
        "role": role,
        "token_version": token_version,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "token_use": ACCESS_TOKEN_USE,
    }
    token = jwt.encode(payload, _jwt_key(settings, for_signing=True), algorithm=settings.jwt_algorithm)
    return AccessToken(
        token=token,
        jti=jti,
        issued_at=issued_at,
        expires_at=expires_at,
        expires_in=settings.jwt_access_ttl_seconds,
    )


def decode_access_token(settings: Settings, token: str, *, now: datetime | None = None) -> AccessClaims:
    """校验 Access Token 签名、算法白名单、签发者、受众、有效期与载荷类型。"""

    if not token or not token.strip():
        raise TokenDecodeError(40101, "未认证或 Token 过期")
    options = {
        "require": ["sub", "sid", "jti", "role", "token_version", "iat", "exp", "iss", "aud"],
        "verify_signature": True,
        # 调用方传入 now（测试/业务时钟）时由下方统一按该时刻校验 exp，保持判定可复现。
        "verify_exp": now is None,
        "verify_iss": True,
        "verify_aud": True,
    }
    try:
        payload = jwt.decode(
            token,
            _jwt_key(settings, for_signing=False),
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            leeway=settings.jwt_leeway_seconds,
            options=options,
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenDecodeError(40101, "登录状态已过期") from exc
    except AuthConfigurationError:
        raise
    except jwt.InvalidTokenError as exc:
        raise TokenDecodeError(40102, "Token 无效") from exc

    # 未启用 PyJWT 内置 exp 校验（仅当调用方传入 now 时），在此按同一时钟补做校验。
    if now is not None:
        exp = payload.get("exp")
        if not isinstance(exp, int) or isinstance(exp, bool):
            raise TokenDecodeError(40102, "Token 无效")
        if now.astimezone(UTC).timestamp() > exp + settings.jwt_leeway_seconds:
            raise TokenDecodeError(40101, "登录状态已过期")

    sub, sid, jti = payload.get("sub"), payload.get("sid"), payload.get("jti")
    role, token_version = payload.get("role"), payload.get("token_version")
    issued_at_ts, expires_at_ts = payload.get("iat"), payload.get("exp")
    if (
        not isinstance(sub, str)
        or not sub.isdigit()
        or not isinstance(sid, str)
        or not sid
        or not isinstance(jti, str)
        or not jti
        or role not in VALID_ROLES
        or not isinstance(token_version, int)
        or isinstance(token_version, bool)
        or token_version < 0
        or not isinstance(issued_at_ts, int)
        or not isinstance(expires_at_ts, int)
    ):
        raise TokenDecodeError(40102, "Token 无效")
    if payload.get("token_use") != ACCESS_TOKEN_USE:
        raise TokenDecodeError(40102, "Token 无效")
    return AccessClaims(
        user_id=int(sub),
        sid=sid,
        jti=jti,
        role=role,
        token_version=token_version,
        issued_at=datetime.fromtimestamp(issued_at_ts, tz=UTC),
        expires_at=datetime.fromtimestamp(expires_at_ts, tz=UTC),
    )


def set_refresh_cookie(response: Response, token: str, settings: Settings) -> None:
    """下发 Refresh Token Cookie：仅限刷新/登出路径，Secure + HttpOnly + SameSite=Strict。"""

    for path in REFRESH_COOKIE_PATHS:
        response.set_cookie(
            key=REFRESH_COOKIE_NAME,
            value=token,
            max_age=settings.refresh_sliding_ttl_seconds,
            path=path,
            secure=True,
            httponly=True,
            samesite="strict",
        )


def clear_refresh_cookie(response: Response) -> None:
    """清除所有路径下的 Refresh Token Cookie。"""

    for path in REFRESH_COOKIE_PATHS:
        response.delete_cookie(
            key=REFRESH_COOKIE_NAME,
            path=path,
            secure=True,
            httponly=True,
            samesite="strict",
        )


class RevocationStore(Protocol):
    """Access Token ``jti`` 短期撤销标记存储。"""

    async def revoke(self, jti: str, ttl_seconds: int) -> None: ...

    async def is_revoked(self, jti: str) -> bool: ...


class InMemoryRevocationStore:
    """单进程内存撤销存储：无 REDIS_URL 时的开发/测试降级实现。"""

    def __init__(self) -> None:
        self._items: dict[str, float] = {}

    async def revoke(self, jti: str, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        self._items[jti] = time.monotonic() + ttl_seconds

    async def is_revoked(self, jti: str) -> bool:
        expires_at = self._items.get(jti)
        if expires_at is None:
            return False
        if expires_at <= time.monotonic():
            self._items.pop(jti, None)
            return False
        return True


class RedisRevocationStore:
    """Redis 撤销存储：键 ``auth:revoked:{jti}``，过期时间与 Access Token 剩余有效期一致。"""

    KEY_PREFIX = "auth:revoked:"

    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._client: Any | None = None

    def _get_client(self) -> Any:
        if self._client is None:
            import redis.asyncio as redis

            self._client = redis.from_url(self._redis_url, decode_responses=True)
        return self._client

    async def revoke(self, jti: str, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        await self._get_client().set(self.KEY_PREFIX + jti, "1", ex=ttl_seconds)

    async def is_revoked(self, jti: str) -> bool:
        return bool(await self._get_client().exists(self.KEY_PREFIX + jti))


def build_revocation_store(settings: Settings) -> RevocationStore:
    """按配置构造撤销存储：配置了 REDIS_URL 用 Redis，否则单进程内存降级。"""

    if settings.redis_url:
        return RedisRevocationStore(settings.redis_url)
    return InMemoryRevocationStore()
