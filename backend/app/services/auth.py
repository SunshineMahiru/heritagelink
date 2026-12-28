"""认证业务 Service（P3-02）：验证码、注册、登录、刷新旋转、登出与当前用户。

Service 只依赖抽象 ``AuthStore`` / ``RateLimiter`` / ``RevocationStore``，
数据库实现见 ``app.db.auth_store``；单元测试可用内存实现替换。
"""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from email_validator import EmailNotValidError, validate_email

from app.core.config import Settings
from app.core.errors import ApiError
from app.core.rate_limit import RateLimiter, RateLimitResult, merge_rate_headers
from app.core.security import (
    AccessClaims,
    RevocationStore,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    sha256_hex,
    verify_dummy_password,
    verify_password,
)
from app.schemas.auth import (
    PHONE_PATTERN,
    AuthUser,
    BuyerProfileOut,
    BuyerRegisterRequest,
    InheritorProfileOut,
    InheritorRegisterRequest,
    LoginRequest,
    MeResponse,
    RegisterRequest,
    RegisterVerificationCodeRequest,
    RegisterVerificationCodeResponse,
    TokenResponse,
    UserProfileUpdateRequest,
)
from app.services.verification import StubVerificationChannel

RESEND_AFTER_SECONDS = 60
MAX_CODE_FAILURES = 5
IP_RATE_LIMIT = 10
IP_RATE_WINDOW_SECONDS = 60
CODE_TARGET_MINUTE_LIMIT = 1
CODE_TARGET_DAY_LIMIT = 5
CODE_IP_HOUR_LIMIT = 10
DAY_SECONDS = 24 * 3600
HOUR_SECONDS = 3600

_BUDGET_RANGE_PATTERN = re.compile(r"^\s*(\d+(?:\.\d{1,2})?)\s*(?:-|~|～|至|到)\s*(\d+(?:\.\d{1,2})?)\s*$")


@dataclass(frozen=True)
class UserRecord:
    id: int
    username: str
    email: str | None
    phone: str | None
    password_hash: str
    role: str
    avatar_url: str | None
    is_active: bool
    is_verified: bool
    token_version: int
    last_login_at: datetime | None
    disabled_at: datetime | None
    disable_reason: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class InheritorProfileRecord:
    user_id: int
    real_name: str
    craft_types: list[str]
    sub_types: list[str]
    region: str | None
    bio: str | None
    studio_name: str | None
    years_exp: int | None
    awards: list[str]
    cert_status: str
    is_certified: bool
    cert_level: str | None


@dataclass(frozen=True)
class BuyerProfileRecord:
    user_id: int
    company_name: str | None
    buyer_type: str
    interested_crafts: list[str]
    budget_min: Decimal | None
    budget_max: Decimal | None
    bio: str | None


@dataclass(frozen=True)
class ChallengeRecord:
    id: int
    target_type: str
    target: str
    purpose: str
    code_hash: str
    expires_at: datetime
    failed_attempts: int
    consumed_at: datetime | None
    created_at: datetime


@dataclass(frozen=True)
class SessionRecord:
    id: int
    sid: str
    user_id: int
    refresh_token_hash: str
    token_family_id: str
    parent_id: int | None
    expires_at: datetime
    absolute_expires_at: datetime
    revoked_at: datetime | None
    revoke_reason: str | None
    user_agent: str | None


@dataclass(frozen=True)
class NewUser:
    username: str
    email: str | None
    phone: str | None
    password_hash: str
    role: str
    is_verified: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class NewInheritorProfile:
    real_name: str
    craft_types: list[str]
    sub_types: list[str]
    region: str
    bio: str | None
    studio_name: str | None
    years_exp: int | None
    awards: list[str]
    cert_status: str
    is_certified: bool
    cert_level: str | None


@dataclass(frozen=True)
class NewBuyerProfile:
    buyer_type: str
    interested_crafts: list[str]
    company_name: str | None
    budget_min: Decimal | None
    budget_max: Decimal | None
    bio: str | None


@dataclass(frozen=True)
class NewSession:
    sid: str
    refresh_token_hash: str
    token_family_id: str
    parent_id: int | None
    expires_at: datetime
    absolute_expires_at: datetime
    user_agent: str | None
    created_at: datetime


class RegisterStatus(StrEnum):
    OK = "ok"
    NOT_FOUND = "not_found"
    TARGET_MISMATCH = "target_mismatch"
    EXPIRED = "expired"
    CONSUMED = "consumed"
    LOCKED = "locked"
    CODE_MISMATCH = "code_mismatch"
    DUPLICATE = "duplicate"


@dataclass(frozen=True)
class RegisterResult:
    status: RegisterStatus
    user: UserRecord | None = None
    session: SessionRecord | None = None
    duplicate_field: str | None = None


class RotateStatus(StrEnum):
    OK = "ok"
    INVALID = "invalid"
    REUSE_DETECTED = "reuse_detected"
    EXPIRED = "expired"
    USER_DISABLED = "user_disabled"


@dataclass(frozen=True)
class RotateResult:
    status: RotateStatus
    user: UserRecord | None = None
    session: SessionRecord | None = None


class AuthStore:
    """认证数据访问协议（由 SQLAlchemy 实现与测试内存实现共同遵循）。"""

    async def find_user_by_identifier(self, kind: str, value: str) -> UserRecord | None: ...

    async def get_user(self, user_id: int) -> UserRecord | None: ...

    async def is_session_active(self, *, user_id: int, sid: str) -> bool: ...

    async def identifier_exists(self, field: str, value: str) -> bool: ...

    async def get_inheritor_profile(self, user_id: int) -> InheritorProfileRecord | None: ...

    async def get_buyer_profile(self, user_id: int) -> BuyerProfileRecord | None: ...

    async def update_inheritor_profile(
        self, user_id: int, changes: dict[str, Any]
    ) -> InheritorProfileRecord | None: ...

    async def update_buyer_profile(self, user_id: int, changes: dict[str, Any]) -> BuyerProfileRecord | None: ...

    async def find_reusable_challenge(
        self, target_type: str, target: str, purpose: str, now: datetime
    ) -> ChallengeRecord | None: ...

    async def create_challenge(
        self,
        *,
        target_type: str,
        target: str,
        purpose: str,
        code_hash: str,
        expires_at: datetime,
        created_at: datetime,
    ) -> ChallengeRecord: ...

    async def register(
        self,
        *,
        challenge_id: int,
        target_type: str,
        target: str,
        purpose: str,
        code_hash: str,
        now: datetime,
        user: NewUser,
        inheritor_profile: NewInheritorProfile | None,
        buyer_profile: NewBuyerProfile | None,
        session: NewSession,
    ) -> RegisterResult: ...

    async def login_success(self, user_id: int, session: NewSession, now: datetime) -> SessionRecord: ...

    async def rotate_session(
        self,
        *,
        old_refresh_token_hash: str,
        new_session: NewSession,
        now: datetime,
    ) -> RotateResult: ...

    async def revoke_sessions_for_logout(
        self,
        *,
        user_id: int,
        sid: str,
        refresh_token_hash: str | None,
        now: datetime,
    ) -> None: ...

    async def logout_all(self, *, user_id: int, now: datetime) -> None: ...


@dataclass(frozen=True)
class Principal:
    user: UserRecord
    claims: AccessClaims


@dataclass(frozen=True)
class VerificationCodeResult:
    data: dict
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AuthResult:
    data: dict
    refresh_token: str
    headers: dict[str, str] = field(default_factory=dict)


def format_utc(value: datetime) -> str:
    """输出 UTC ISO 8601 字符串（``Z`` 结尾）。"""

    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def mask_phone(phone: str) -> str:
    if len(phone) >= 7:
        return f"{phone[:3]}****{phone[-4:]}"
    return "****"


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    prefix = local[0] if local else "*"
    return f"{prefix}***@{domain}"


def mask_target(target_type: str, target: str) -> str:
    return mask_phone(target) if target_type == "phone" else mask_email(target)


def normalize_identifier(value: str) -> tuple[str, str]:
    """把登录标识规范化为 (查询字段, 规范化值)：手机号、邮箱或用户名。"""

    text = value.strip()
    if PHONE_PATTERN.match(text):
        return "phone", text
    if "@" in text:
        try:
            return "email", validate_email(text, check_deliverability=False).normalized.lower()
        except EmailNotValidError:
            return "username", text
    return "username", text


def parse_budget_range(value: str | None) -> tuple[Decimal | None, Decimal | None]:
    """把展示偏好 ``budget_range`` 解析为预算上下限；无法解析时返回 (None, None)。

    数据库设计 v1.5 的 ``buyer_profiles`` 仅有 ``budget_min/budget_max`` 数值列，
    没有与接口 2.3 ``budget_range`` 字符串一一对应的列；P0 仅对可解析的区间写入数值列，
    非区间文本按展示偏好不参与金额计算的原则不落库（已在交付说明中标注待设计确认）。
    """

    if not value:
        return None, None
    matched = _BUDGET_RANGE_PATTERN.match(value)
    if not matched:
        return None, None
    try:
        low, high = Decimal(matched.group(1)), Decimal(matched.group(2))
    except InvalidOperation:
        return None, None
    if low < 0 or high < low:
        return None, None
    return low, high


def _format_decimal(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def budget_range_text(profile: BuyerProfileRecord) -> str | None:
    if profile.budget_min is not None and profile.budget_max is not None:
        return f"{_format_decimal(profile.budget_min)}-{_format_decimal(profile.budget_max)}"
    return None


class AuthService:
    """认证业务入口。"""

    def __init__(
        self,
        *,
        settings: Settings,
        store: AuthStore,
        limiter: RateLimiter,
        revocation: RevocationStore,
        clock: Callable[[], datetime] | None = None,
        verification_channel: StubVerificationChannel | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._limiter = limiter
        self._revocation = revocation
        self._clock = clock or (lambda: datetime.now(UTC))
        if verification_channel is not None:
            self._verification_channel: StubVerificationChannel | None = verification_channel
        elif settings.verification_code_provider == "stub":
            self._verification_channel = StubVerificationChannel()
        else:
            self._verification_channel = None

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    async def _auth_user_payload(self, user: UserRecord) -> dict:
        cert_status: str | None = None
        if user.role == "inheritor":
            profile = await self._store.get_inheritor_profile(user.id)
            cert_status = profile.cert_status if profile else None
        payload = AuthUser(
            id=user.id,
            username=user.username,
            phone=mask_phone(user.phone) if user.phone else None,
            email=mask_email(user.email) if user.email else None,
            role=user.role,
            avatar_url=user.avatar_url,
            is_active=user.is_active,
            is_verified=user.is_verified,
            cert_status=cert_status,
            created_at=format_utc(user.created_at),
            updated_at=format_utc(user.updated_at),
        )
        return payload.model_dump()

    async def _issue_auth_result(
        self,
        user: UserRecord,
        *,
        sid: str,
        refresh_token: str,
        now: datetime,
        headers: dict[str, str] | None = None,
    ) -> AuthResult:
        access = create_access_token(
            self._settings,
            user_id=user.id,
            sid=sid,
            role=user.role,
            token_version=user.token_version,
            now=now,
        )
        token_payload = TokenResponse(
            access_token=access.token,
            token_type="Bearer",
            expires_in=access.expires_in,
            user=AuthUser.model_validate(await self._auth_user_payload(user)),
        )
        return AuthResult(
            data=token_payload.model_dump(mode="json"),
            refresh_token=refresh_token,
            headers=headers or {},
        )

    def _new_session(
        self,
        *,
        user_id: int,
        now: datetime,
        user_agent: str | None,
    ) -> tuple[NewSession, str]:
        refresh_token = generate_refresh_token()
        sid = str(uuid.uuid4())
        family = str(uuid.uuid4())
        sliding = now + timedelta(seconds=self._settings.refresh_sliding_ttl_seconds)
        absolute = now + timedelta(seconds=self._settings.refresh_absolute_ttl_seconds)
        session = NewSession(
            sid=sid,
            refresh_token_hash=sha256_hex(refresh_token),
            token_family_id=family,
            parent_id=None,
            expires_at=min(sliding, absolute),
            absolute_expires_at=absolute,
            user_agent=user_agent[:500] if user_agent else None,
            created_at=now,
        )
        return session, refresh_token

    async def _generate_code(self) -> str:
        if self._settings.verification_code_provider == "stub" and self._verification_channel is not None:
            return self._verification_channel.generate_code()
        # 真实短信/邮件网关属于 P0 非生产测试桩口径之外的部署项，接入前按依赖不可用处理。
        raise ApiError(503, 50301, "验证码服务暂不可用")

    # ------------------------------------------------------------------ 验证码
    async def send_verification_code(
        self, payload: RegisterVerificationCodeRequest, *, client_ip: str
    ) -> VerificationCodeResult:
        target_type, target, purpose = payload.target_type, payload.target, payload.purpose
        assert target is not None
        now = self._now()

        if await self._store.identifier_exists(target_type, target):
            label = "手机号" if target_type == "phone" else "邮箱"
            raise ApiError(409, 40902, f"该{label}已注册")

        existing = await self._store.find_reusable_challenge(target_type, target, purpose, now)
        if existing is not None:
            expires_in = max(1, math.ceil((existing.expires_at - now).total_seconds()))
            resend_after = max(0, RESEND_AFTER_SECONDS - int((now - existing.created_at).total_seconds()))
            body = RegisterVerificationCodeResponse(
                challenge_id=existing.id,
                target_type=existing.target_type,
                target_masked=mask_target(target_type, target),
                expires_in=min(expires_in, self._settings.verification_code_ttl_seconds),
                resend_after=min(resend_after, RESEND_AFTER_SECONDS),
            )
            return VerificationCodeResult(data=body.model_dump())

        rules = (
            (f"auth:code:target:{target_type}:{target}:1m", CODE_TARGET_MINUTE_LIMIT, 60),
            (
                f"auth:code:target:{target_type}:{target}:1d",
                CODE_TARGET_DAY_LIMIT,
                DAY_SECONDS,
            ),
            (f"auth:code:ip:{client_ip}:1h", CODE_IP_HOUR_LIMIT, HOUR_SECONDS),
        )
        for key, limit, window in rules:
            decision = await self._limiter.peek(key, limit, window)
            if not decision.allowed:
                raise ApiError(
                    429,
                    42901,
                    "请求过于频繁，请稍后再试",
                    headers=decision.headers(),
                )

        code = await self._generate_code()
        expires_at = now + timedelta(seconds=self._settings.verification_code_ttl_seconds)
        challenge = await self._store.create_challenge(
            target_type=target_type,
            target=target,
            purpose=purpose,
            code_hash=sha256_hex(code),
            expires_at=expires_at,
            created_at=now,
        )
        if self._verification_channel is not None:
            self._verification_channel.deliver(target_type=target_type, target=target, purpose=purpose, code=code)
        consumed = [await self._limiter.consume(key, limit, window) for key, limit, window in rules]
        body = RegisterVerificationCodeResponse(
            challenge_id=challenge.id,
            target_type=target_type,
            target_masked=mask_target(target_type, target),
            expires_in=self._settings.verification_code_ttl_seconds,
            resend_after=RESEND_AFTER_SECONDS,
        )
        return VerificationCodeResult(data=body.model_dump(), headers=merge_rate_headers(*consumed))

    # ------------------------------------------------------------------ 注册
    async def register(self, payload: RegisterRequest, *, client_ip: str, user_agent: str | None) -> AuthResult:
        now = self._now()
        ip_decision = await self._limiter.consume(
            f"auth:register:ip:{client_ip}", IP_RATE_LIMIT, IP_RATE_WINDOW_SECONDS
        )
        if not ip_decision.allowed:
            raise ApiError(429, 42901, "请求过于频繁，请稍后再试", headers=ip_decision.headers())

        if isinstance(payload, InheritorRegisterRequest):
            target_type = "phone"
            target = payload.phone or ""
        else:
            assert isinstance(payload, BuyerRegisterRequest)
            if payload.phone is not None:
                target_type, target = "phone", payload.phone
            else:
                target_type, target = "email", payload.email or ""

        for field_name, value, label in (
            ("username", payload.username, "用户名"),
            ("phone", payload.phone, "手机号"),
            ("email", payload.email, "邮箱"),
        ):
            if value is not None and await self._store.identifier_exists(field_name, value):
                raise ApiError(
                    409,
                    40902,
                    f"该{label}已注册",
                    headers=merge_rate_headers(ip_decision),
                )

        session, refresh_token = self._new_session(user_id=0, now=now, user_agent=user_agent)
        new_user = NewUser(
            username=payload.username,
            email=payload.email,
            phone=payload.phone,
            password_hash=hash_password(payload.password),
            role=payload.role,
            is_verified=True,
            created_at=now,
            updated_at=now,
        )
        inheritor_profile: NewInheritorProfile | None = None
        buyer_profile: NewBuyerProfile | None = None
        if isinstance(payload, InheritorRegisterRequest):
            # P0 免审：传承人资料完整即视为已认证。
            inheritor_profile = NewInheritorProfile(
                real_name=payload.real_name,
                craft_types=list(payload.craft_types),
                sub_types=list(payload.sub_types),
                region=payload.region,
                bio=payload.bio,
                studio_name=payload.studio_name,
                years_exp=payload.years_exp,
                awards=list(payload.awards),
                cert_status="verified",
                is_certified=True,
                cert_level=None,
            )
        else:
            budget_min, budget_max = parse_budget_range(payload.budget_range)
            buyer_profile = NewBuyerProfile(
                buyer_type=payload.buyer_type,
                interested_crafts=list(payload.interested_crafts),
                company_name=payload.company_name,
                budget_min=budget_min,
                budget_max=budget_max,
                bio=payload.bio,
            )

        result = await self._store.register(
            challenge_id=payload.challenge_id,
            target_type=target_type,
            target=target,
            purpose="register",
            code_hash=sha256_hex(payload.verification_code),
            now=now,
            user=new_user,
            inheritor_profile=inheritor_profile,
            buyer_profile=buyer_profile,
            session=session,
        )
        if result.status is not RegisterStatus.OK or result.user is None:
            self._raise_register_error(result, ip_decision)
        assert result.user is not None
        headers = merge_rate_headers(ip_decision)
        return await self._issue_auth_result(
            result.user,
            sid=session.sid,
            refresh_token=refresh_token,
            now=now,
            headers=headers,
        )

    @staticmethod
    def _raise_register_error(result: RegisterResult, ip_decision: RateLimitResult) -> None:
        if result.status is RegisterStatus.DUPLICATE:
            message = "账号信息已存在"
            if result.duplicate_field == "username":
                message = "该用户名已注册"
            elif result.duplicate_field == "phone":
                message = "该手机号已注册"
            elif result.duplicate_field == "email":
                message = "该邮箱已注册"
            raise ApiError(409, 40902, message, headers=merge_rate_headers(ip_decision))
        raise ApiError(
            400,
            40004,
            "验证码错误、过期或已使用",
            headers=merge_rate_headers(ip_decision),
        )

    # ------------------------------------------------------------------ 登录
    async def login(self, payload: LoginRequest, *, client_ip: str, user_agent: str | None) -> AuthResult:
        now = self._now()
        ip_decision = await self._limiter.consume(f"auth:login:ip:{client_ip}", IP_RATE_LIMIT, IP_RATE_WINDOW_SECONDS)
        if not ip_decision.allowed:
            raise ApiError(429, 42901, "请求过于频繁，请稍后再试", headers=ip_decision.headers())

        kind, normalized = normalize_identifier(payload.identifier)
        user = await self._store.find_user_by_identifier(kind, normalized)
        password_ok = False
        if user is None:
            verify_dummy_password(payload.password)
        else:
            password_ok = verify_password(user.password_hash, payload.password)

        if user is None or not password_ok:
            failure = await self._limiter.consume(f"auth:login:id:{normalized}", IP_RATE_LIMIT, IP_RATE_WINDOW_SECONDS)
            if not failure.allowed:
                raise ApiError(429, 42901, "请求过于频繁，请稍后再试", headers=failure.headers())
            raise ApiError(
                400,
                40005,
                "登录标识或密码错误",
                headers=merge_rate_headers(ip_decision, failure),
            )

        if not user.is_active:
            raise ApiError(401, 40103, "账号已被禁用", headers=merge_rate_headers(ip_decision))

        session, refresh_token = self._new_session(user_id=user.id, now=now, user_agent=user_agent)
        await self._store.login_success(user.id, session, now)
        return await self._issue_auth_result(
            user,
            sid=session.sid,
            refresh_token=refresh_token,
            now=now,
            headers=merge_rate_headers(ip_decision),
        )

    # ------------------------------------------------------------------ 刷新
    async def refresh(self, refresh_token: str | None, *, client_ip: str) -> AuthResult:
        now = self._now()
        ip_decision = await self._limiter.consume(f"auth:refresh:ip:{client_ip}", IP_RATE_LIMIT, IP_RATE_WINDOW_SECONDS)
        if not ip_decision.allowed:
            raise ApiError(429, 42901, "请求过于频繁，请稍后再试", headers=ip_decision.headers())
        if not refresh_token:
            raise ApiError(401, 40102, "登录状态无效，请重新登录", headers=merge_rate_headers(ip_decision))

        new_refresh_token = generate_refresh_token()
        new_sid = str(uuid.uuid4())
        sliding = now + timedelta(seconds=self._settings.refresh_sliding_ttl_seconds)
        new_session = NewSession(
            sid=new_sid,
            refresh_token_hash=sha256_hex(new_refresh_token),
            token_family_id="",
            parent_id=None,
            expires_at=sliding,
            absolute_expires_at=now + timedelta(seconds=self._settings.refresh_absolute_ttl_seconds),
            user_agent=None,
            created_at=now,
        )
        result = await self._store.rotate_session(
            old_refresh_token_hash=sha256_hex(refresh_token),
            new_session=new_session,
            now=now,
        )
        headers = merge_rate_headers(ip_decision)
        if result.status is RotateStatus.REUSE_DETECTED:
            raise ApiError(
                401,
                40102,
                "登录状态已失效，请重新登录",
                headers=headers,
                clear_cookies=True,
            )
        if result.status is RotateStatus.EXPIRED:
            raise ApiError(
                401,
                40102,
                "登录状态已过期，请重新登录",
                headers=headers,
                clear_cookies=True,
            )
        if result.status is RotateStatus.USER_DISABLED:
            raise ApiError(401, 40103, "账号已被禁用", headers=headers, clear_cookies=True)
        if result.status is RotateStatus.INVALID or result.user is None:
            raise ApiError(
                401,
                40102,
                "登录状态无效，请重新登录",
                headers=headers,
                clear_cookies=True,
            )
        return await self._issue_auth_result(
            result.user,
            sid=new_sid,
            refresh_token=new_refresh_token,
            now=now,
            headers=headers,
        )

    # ------------------------------------------------------------------ 鉴权
    async def authenticate(
        self,
        token: str,
        *,
        allow_revoked: bool = False,
        allow_stale_version: bool = False,
    ) -> Principal:
        claims = decode_access_token(self._settings, token, now=self._now())
        if not allow_revoked and await self._revocation.is_revoked(claims.jti):
            raise ApiError(401, 40102, "Token 无效")
        user = await self._store.get_user(claims.user_id)
        if user is None:
            raise ApiError(401, 40102, "Token 无效")
        if not user.is_active:
            raise ApiError(401, 40103, "账号已被禁用")
        if claims.role != user.role:
            raise ApiError(401, 40102, "Token 无效")
        if not allow_stale_version and claims.token_version != user.token_version:
            raise ApiError(401, 40102, "Token 无效")
        # Access Token 绑定签发时的会话 sid；Refresh 重放触发家族撤销、登出或会话失效后，
        # 对应会话 revoked_at 非空，既有 Access Token 必须立即失效（架构 10.1）。
        if not allow_revoked and not await self._store.is_session_active(user_id=claims.user_id, sid=claims.sid):
            raise ApiError(401, 40102, "Token 无效")
        return Principal(user=user, claims=claims)

    # ------------------------------------------------------------------ 当前用户
    async def me(self, principal: Principal) -> dict:
        user_payload = await self._auth_user_payload(principal.user)
        inheritor_out: InheritorProfileOut | None = None
        buyer_out: BuyerProfileOut | None = None
        if principal.user.role == "inheritor":
            record = await self._store.get_inheritor_profile(principal.user.id)
            if record is not None:
                inheritor_out = InheritorProfileOut(
                    real_name=record.real_name,
                    craft_types=record.craft_types,
                    sub_types=record.sub_types,
                    region=record.region,
                    studio_name=record.studio_name,
                    years_exp=record.years_exp,
                    bio=record.bio,
                    awards=record.awards,
                    cert_status=record.cert_status,
                    is_certified=record.is_certified,
                    cert_level=record.cert_level,
                )
        if principal.user.role == "buyer":
            record = await self._store.get_buyer_profile(principal.user.id)
            if record is not None:
                buyer_out = BuyerProfileOut(
                    buyer_type=record.buyer_type,
                    interested_crafts=record.interested_crafts,
                    company_name=record.company_name,
                    budget_range=budget_range_text(record),
                    bio=record.bio,
                )
        response = MeResponse.model_validate(
            {
                "user": user_payload,
                "inheritor_profile": inheritor_out.model_dump() if inheritor_out else None,
                "buyer_profile": buyer_out.model_dump() if buyer_out else None,
            }
        )
        return response.model_dump(mode="json")

    async def update_me(self, principal: Principal, payload: UserProfileUpdateRequest) -> dict:
        fields = set(payload.model_fields_set)
        if not fields:
            raise ApiError(400, 40001, "请至少提供一个要修改的资料字段")
        role_allowed = {
            "inheritor": ({"real_name", "region", "studio_name", "bio"}, "update_inheritor_profile"),
            "buyer": ({"company_name", "bio"}, "update_buyer_profile"),
        }
        role_entry = role_allowed.get(principal.user.role)
        if role_entry is None or fields - role_entry[0]:
            raise ApiError(400, 40001, "存在当前角色不可修改的资料字段（请核对字段与角色匹配）")

        changes: dict[str, Any] = {}
        for key in sorted(fields):
            raw = getattr(payload, key)
            cleaned = raw.strip() if isinstance(raw, str) else None
            if key in {"real_name", "region"} and not cleaned:
                raise ApiError(400, 40001, f"{key} 不能为空")
            changes[key] = cleaned or None

        method = getattr(self._store, role_entry[1])
        updated = await method(principal.user.id, changes)
        if updated is None:
            raise ApiError(404, 40401, "未找到对应的用户资料记录")
        return await self.me(principal)

    # ------------------------------------------------------------------ 登出
    async def logout(self, principal: Principal, refresh_token: str | None) -> None:
        now = self._now()
        remaining = int((principal.claims.expires_at - now).total_seconds())
        if remaining > 0:
            await self._revocation.revoke(principal.claims.jti, remaining)
        refresh_hash = sha256_hex(refresh_token) if refresh_token else None
        await self._store.revoke_sessions_for_logout(
            user_id=principal.user.id,
            sid=principal.claims.sid,
            refresh_token_hash=refresh_hash,
            now=now,
        )

    async def logout_all(self, principal: Principal) -> None:
        now = self._now()
        # 已执行过全部登出的旧 Access Token 重复调用：幂等返回，不重复递增 token_version。
        if principal.claims.token_version < principal.user.token_version:
            return
        remaining = int((principal.claims.expires_at - now).total_seconds())
        if remaining > 0:
            await self._revocation.revoke(principal.claims.jti, remaining)
        await self._store.logout_all(user_id=principal.user.id, now=now)
