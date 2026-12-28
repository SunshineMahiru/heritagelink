"""认证模块 SQLAlchemy 数据访问实现（P3-02）。

使用参数化原生 SQL 与初始迁移 ``0001_initial_schema`` 对齐，不重复定义 ORM 模型；
需要原子性的注册验证码消费、Refresh Token 旋转与重用检测均放在数据库事务内完成
（行锁 ``FOR UPDATE``），避免并发刷新产生两个有效会话。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from psycopg.errors import UniqueViolation
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import AuthConfigurationError
from app.db.session import Database
from app.services.auth import (
    AuthStore,
    BuyerProfileRecord,
    ChallengeRecord,
    InheritorProfileRecord,
    NewBuyerProfile,
    NewInheritorProfile,
    NewSession,
    NewUser,
    RegisterResult,
    RegisterStatus,
    RotateResult,
    RotateStatus,
    SessionRecord,
    UserRecord,
)

_USER_COLUMNS = (
    "id, username, email, phone, password_hash, role, avatar_url, is_active, is_verified, "
    "token_version, last_login_at, disabled_at, disable_reason, created_at, updated_at"
)
_PROFILE_COLUMNS = (
    "user_id, real_name, craft_types, sub_types, region, bio, studio_name, years_exp, "
    "awards, cert_status, is_certified, cert_level"
)
_BUYER_COLUMNS = "user_id, company_name, buyer_type, interested_crafts, budget_min, budget_max, bio"
_CHALLENGE_COLUMNS = (
    "id, target_type, target, purpose, code_hash, expires_at, failed_attempts, " "consumed_at, created_at"
)
_SESSION_COLUMNS = (
    "id, sid::text AS sid, user_id, refresh_token_hash, token_family_id::text AS token_family_id, "
    "parent_id, expires_at, absolute_expires_at, revoked_at, revoke_reason, user_agent"
)
_IDENTIFIER_FIELDS = frozenset({"username", "phone", "email"})


def _user_from_row(row: Mapping[str, Any]) -> UserRecord:
    return UserRecord(**dict(row))


def _challenge_from_row(row: Mapping[str, Any]) -> ChallengeRecord:
    return ChallengeRecord(**dict(row))


def _session_from_row(row: Mapping[str, Any]) -> SessionRecord:
    return SessionRecord(**dict(row))


class SqlAlchemyAuthStore(AuthStore):
    """基于 PostgreSQL 的认证数据访问实现。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    def _session_factory(self):
        if not self._database.configured:
            raise AuthConfigurationError("数据库未配置，无法执行认证操作")
        return self._database.session_factory

    async def find_user_by_identifier(self, kind: str, value: str) -> UserRecord | None:
        if kind not in _IDENTIFIER_FIELDS:
            raise ValueError(f"不支持的登录标识类型：{kind}")
        query = text(f"SELECT {_USER_COLUMNS} FROM users WHERE {kind} = :value LIMIT 1")
        async with self._session_factory()() as session:
            row = (await session.execute(query, {"value": value})).mappings().one_or_none()
        return _user_from_row(row) if row else None

    async def get_user(self, user_id: int) -> UserRecord | None:
        query = text(f"SELECT {_USER_COLUMNS} FROM users WHERE id = :user_id")
        async with self._session_factory()() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        return _user_from_row(row) if row else None

    async def is_session_active(self, *, user_id: int, sid: str) -> bool:
        query = text(
            "SELECT 1 FROM auth_sessions "
            "WHERE user_id = :user_id AND sid::text = :sid AND revoked_at IS NULL LIMIT 1"
        )
        async with self._session_factory()() as session:
            row = (await session.execute(query, {"user_id": user_id, "sid": sid})).first()
        return row is not None

    async def identifier_exists(self, field: str, value: str) -> bool:
        if field not in _IDENTIFIER_FIELDS:
            raise ValueError(f"不支持的唯一字段：{field}")
        query = text(f"SELECT 1 FROM users WHERE {field} = :value LIMIT 1")
        async with self._session_factory()() as session:
            return (await session.execute(query, {"value": value})).first() is not None

    async def get_inheritor_profile(self, user_id: int) -> InheritorProfileRecord | None:
        query = text(f"SELECT {_PROFILE_COLUMNS} FROM inheritor_profiles WHERE user_id = :user_id")
        async with self._session_factory()() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        return InheritorProfileRecord(**dict(row)) if row else None

    async def get_buyer_profile(self, user_id: int) -> BuyerProfileRecord | None:
        query = text(f"SELECT {_BUYER_COLUMNS} FROM buyer_profiles WHERE user_id = :user_id")
        async with self._session_factory()() as session:
            row = (await session.execute(query, {"user_id": user_id})).mappings().one_or_none()
        return BuyerProfileRecord(**dict(row)) if row else None

    async def update_inheritor_profile(self, user_id: int, changes: dict[str, Any]) -> InheritorProfileRecord | None:
        allowed = {"real_name", "region", "studio_name", "bio"}
        if not changes or set(changes) - allowed:
            raise ValueError("不支持更新的传承人资料字段")
        assignments = ", ".join(f"{key} = :{key}" for key in sorted(changes))
        params = {**changes, "user_id": user_id}
        query = text(
            f"UPDATE inheritor_profiles SET {assignments} WHERE user_id = :user_id RETURNING {_PROFILE_COLUMNS}"
        )
        async with self._session_factory()() as db:
            async with db.begin():
                row = (await db.execute(query, params)).mappings().one_or_none()
        return InheritorProfileRecord(**dict(row)) if row else None

    async def update_buyer_profile(self, user_id: int, changes: dict[str, Any]) -> BuyerProfileRecord | None:
        allowed = {"company_name", "bio"}
        if not changes or set(changes) - allowed:
            raise ValueError("不支持更新的买家资料字段")
        assignments = ", ".join(f"{key} = :{key}" for key in sorted(changes))
        params = {**changes, "user_id": user_id}
        query = text(f"UPDATE buyer_profiles SET {assignments} WHERE user_id = :user_id RETURNING {_BUYER_COLUMNS}")
        async with self._session_factory()() as db:
            async with db.begin():
                row = (await db.execute(query, params)).mappings().one_or_none()
        return BuyerProfileRecord(**dict(row)) if row else None

    async def find_reusable_challenge(
        self, target_type: str, target: str, purpose: str, now: datetime
    ) -> ChallengeRecord | None:
        query = text(
            f"SELECT {_CHALLENGE_COLUMNS} FROM verification_challenges "
            "WHERE target_type = :target_type AND target = :target AND purpose = :purpose "
            "AND consumed_at IS NULL AND failed_attempts < :max_failures AND expires_at > :now "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        )
        async with self._session_factory()() as session:
            row = (
                (
                    await session.execute(
                        query,
                        {
                            "target_type": target_type,
                            "target": target,
                            "purpose": purpose,
                            "max_failures": 5,
                            "now": now,
                        },
                    )
                )
                .mappings()
                .one_or_none()
            )
        return _challenge_from_row(row) if row else None

    async def create_challenge(
        self,
        *,
        target_type: str,
        target: str,
        purpose: str,
        code_hash: str,
        expires_at: datetime,
        created_at: datetime,
    ) -> ChallengeRecord:
        query = text(
            "INSERT INTO verification_challenges "
            "(target_type, target, purpose, code_hash, expires_at, created_at) "
            "VALUES (:target_type, :target, :purpose, :code_hash, :expires_at, :created_at) "
            f"RETURNING {_CHALLENGE_COLUMNS}"
        )
        async with self._session_factory()() as session:
            async with session.begin():
                row = (
                    (
                        await session.execute(
                            query,
                            {
                                "target_type": target_type,
                                "target": target,
                                "purpose": purpose,
                                "code_hash": code_hash,
                                "expires_at": expires_at,
                                "created_at": created_at,
                            },
                        )
                    )
                    .mappings()
                    .one()
                )
        return _challenge_from_row(row)

    async def _insert_session_for_user(self, conn: AsyncSession, user_id: int, session: NewSession) -> SessionRecord:
        query = text(
            "INSERT INTO auth_sessions "
            "(sid, user_id, refresh_token_hash, token_family_id, parent_id, expires_at, "
            "absolute_expires_at, user_agent, created_at) "
            "VALUES (CAST(:sid AS uuid), :user_id, :refresh_token_hash, "
            "CAST(:token_family_id AS uuid), :parent_id, :expires_at, :absolute_expires_at, "
            ":user_agent, :created_at) "
            f"RETURNING {_SESSION_COLUMNS}"
        )
        row = (
            (
                await conn.execute(
                    query,
                    {
                        "sid": session.sid,
                        "user_id": user_id,
                        "refresh_token_hash": session.refresh_token_hash,
                        "token_family_id": session.token_family_id,
                        "parent_id": session.parent_id,
                        "expires_at": session.expires_at,
                        "absolute_expires_at": session.absolute_expires_at,
                        "user_agent": session.user_agent,
                        "created_at": session.created_at,
                    },
                )
            )
            .mappings()
            .one()
        )
        return _session_from_row(row)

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
    ) -> RegisterResult:
        sf = self._session_factory()
        async with sf() as db:
            try:
                async with db.begin():
                    challenge_row = (
                        (
                            await db.execute(
                                text(
                                    f"SELECT {_CHALLENGE_COLUMNS} FROM verification_challenges "
                                    "WHERE id = :id FOR UPDATE"
                                ),
                                {"id": challenge_id},
                            )
                        )
                        .mappings()
                        .one_or_none()
                    )
                    if challenge_row is None:
                        return RegisterResult(RegisterStatus.NOT_FOUND)
                    challenge = _challenge_from_row(challenge_row)
                    if (
                        challenge.target_type != target_type
                        or challenge.target != target
                        or challenge.purpose != purpose
                    ):
                        return RegisterResult(RegisterStatus.TARGET_MISMATCH)
                    if challenge.consumed_at is not None:
                        return RegisterResult(RegisterStatus.CONSUMED)
                    if challenge.expires_at <= now:
                        return RegisterResult(RegisterStatus.EXPIRED)
                    if challenge.failed_attempts >= 5:
                        return RegisterResult(RegisterStatus.LOCKED)
                    if challenge.code_hash != code_hash:
                        await db.execute(
                            text(
                                "UPDATE verification_challenges "
                                "SET failed_attempts = failed_attempts + 1 WHERE id = :id"
                            ),
                            {"id": challenge_id},
                        )
                        return RegisterResult(RegisterStatus.CODE_MISMATCH)

                    try:
                        async with db.begin_nested():
                            user_row = (
                                (
                                    await db.execute(
                                        text(
                                            "INSERT INTO users "
                                            "(username, email, phone, password_hash, role, "
                                            "is_verified, created_at, updated_at) VALUES "
                                            "(:username, :email, :phone, :password_hash, :role, "
                                            ":is_verified, :created_at, :updated_at) "
                                            f"RETURNING {_USER_COLUMNS}"
                                        ),
                                        {
                                            "username": user.username,
                                            "email": user.email,
                                            "phone": user.phone,
                                            "password_hash": user.password_hash,
                                            "role": user.role,
                                            "is_verified": user.is_verified,
                                            "created_at": user.created_at,
                                            "updated_at": user.updated_at,
                                        },
                                    )
                                )
                                .mappings()
                                .one()
                            )
                    except IntegrityError as exc:
                        if isinstance(exc.orig, UniqueViolation):
                            constraint = getattr(exc.orig.diag, "constraint_name", "") or ""
                            duplicate_field = next((f for f in ("username", "phone", "email") if f in constraint), None)
                            return RegisterResult(RegisterStatus.DUPLICATE, duplicate_field=duplicate_field)
                        raise
                    user_record = _user_from_row(user_row)

                    if inheritor_profile is not None:
                        await db.execute(
                            text(
                                "INSERT INTO inheritor_profiles "
                                "(user_id, real_name, craft_types, sub_types, region, bio, "
                                "studio_name, years_exp, awards, cert_status, is_certified, "
                                "cert_level, created_at, updated_at) VALUES "
                                "(:user_id, :real_name, :craft_types, :sub_types, :region, :bio, "
                                ":studio_name, :years_exp, :awards, :cert_status, :is_certified, "
                                ":cert_level, :created_at, :updated_at)"
                            ),
                            {
                                "user_id": user_record.id,
                                "real_name": inheritor_profile.real_name,
                                "craft_types": inheritor_profile.craft_types,
                                "sub_types": inheritor_profile.sub_types,
                                "region": inheritor_profile.region,
                                "bio": inheritor_profile.bio,
                                "studio_name": inheritor_profile.studio_name,
                                "years_exp": inheritor_profile.years_exp,
                                "awards": inheritor_profile.awards,
                                "cert_status": inheritor_profile.cert_status,
                                "is_certified": inheritor_profile.is_certified,
                                "cert_level": inheritor_profile.cert_level,
                                "created_at": now,
                                "updated_at": now,
                            },
                        )
                    elif buyer_profile is not None:
                        await db.execute(
                            text(
                                "INSERT INTO buyer_profiles "
                                "(user_id, company_name, buyer_type, interested_crafts, "
                                "budget_min, budget_max, bio, created_at, updated_at) VALUES "
                                "(:user_id, :company_name, :buyer_type, :interested_crafts, "
                                ":budget_min, :budget_max, :bio, :created_at, :updated_at)"
                            ),
                            {
                                "user_id": user_record.id,
                                "company_name": buyer_profile.company_name,
                                "buyer_type": buyer_profile.buyer_type,
                                "interested_crafts": buyer_profile.interested_crafts,
                                "budget_min": buyer_profile.budget_min,
                                "budget_max": buyer_profile.budget_max,
                                "bio": buyer_profile.bio,
                                "created_at": now,
                                "updated_at": now,
                            },
                        )

                    session_record = await self._insert_session_for_user(db, user_record.id, session)
                    await db.execute(
                        text("UPDATE verification_challenges SET consumed_at = :now WHERE id = :id"),
                        {"now": now, "id": challenge_id},
                    )
                    return RegisterResult(RegisterStatus.OK, user=user_record, session=session_record)
            except Exception:
                raise

    async def login_success(self, user_id: int, session: NewSession, now: datetime) -> SessionRecord:
        async with self._session_factory()() as db:
            async with db.begin():
                await db.execute(
                    text("UPDATE users SET last_login_at = :now, updated_at = :now WHERE id = :id"),
                    {"now": now, "id": user_id},
                )
                return await self._insert_session_for_user(db, user_id, session)

    async def rotate_session(
        self,
        *,
        old_refresh_token_hash: str,
        new_session: NewSession,
        now: datetime,
    ) -> RotateResult:
        async with self._session_factory()() as db:
            async with db.begin():
                row = (
                    (
                        await db.execute(
                            text(
                                f"SELECT {_SESSION_COLUMNS} FROM auth_sessions "
                                "WHERE refresh_token_hash = :token_hash FOR UPDATE"
                            ),
                            {"token_hash": old_refresh_token_hash},
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is None:
                    return RotateResult(RotateStatus.INVALID)
                old = _session_from_row(row)
                if old.revoked_at is not None:
                    if old.revoke_reason == "rotated":
                        await db.execute(
                            text(
                                "UPDATE auth_sessions SET revoked_at = :now, "
                                "revoke_reason = 'reuse_detected' "
                                "WHERE token_family_id = CAST(:family AS uuid) "
                                "AND revoked_at IS NULL"
                            ),
                            {"now": now, "family": old.token_family_id},
                        )
                        return RotateResult(RotateStatus.REUSE_DETECTED)
                    return RotateResult(RotateStatus.INVALID)
                if old.expires_at <= now or old.absolute_expires_at <= now:
                    await db.execute(
                        text("UPDATE auth_sessions SET revoked_at = :now, revoke_reason = 'other' " "WHERE id = :id"),
                        {"now": now, "id": old.id},
                    )
                    return RotateResult(RotateStatus.EXPIRED)
                user_row = (
                    (
                        await db.execute(
                            text(f"SELECT {_USER_COLUMNS} FROM users WHERE id = :user_id"),
                            {"user_id": old.user_id},
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if user_row is None:
                    await db.execute(
                        text(
                            "UPDATE auth_sessions SET revoked_at = :now, "
                            "revoke_reason = 'admin_disabled' WHERE id = :id"
                        ),
                        {"now": now, "id": old.id},
                    )
                    return RotateResult(RotateStatus.USER_DISABLED)
                user = _user_from_row(user_row)
                if not user.is_active:
                    await db.execute(
                        text(
                            "UPDATE auth_sessions SET revoked_at = :now, "
                            "revoke_reason = 'admin_disabled' WHERE id = :id"
                        ),
                        {"now": now, "id": old.id},
                    )
                    return RotateResult(RotateStatus.USER_DISABLED)
                await db.execute(
                    text(
                        "UPDATE auth_sessions SET revoked_at = :now, revoke_reason = 'rotated', "
                        "last_used_at = :now WHERE id = :id"
                    ),
                    {"now": now, "id": old.id},
                )
                rotated = NewSession(
                    sid=new_session.sid,
                    refresh_token_hash=new_session.refresh_token_hash,
                    token_family_id=old.token_family_id,
                    parent_id=old.id,
                    expires_at=min(new_session.expires_at, old.absolute_expires_at),
                    absolute_expires_at=old.absolute_expires_at,
                    user_agent=old.user_agent,
                    created_at=new_session.created_at,
                )
                session_record = await self._insert_session_for_user(db, old.user_id, rotated)
                return RotateResult(RotateStatus.OK, user=user, session=session_record)

    async def revoke_sessions_for_logout(
        self,
        *,
        user_id: int,
        sid: str,
        refresh_token_hash: str | None,
        now: datetime,
    ) -> None:
        condition = "sid = CAST(:sid AS uuid)"
        params: dict[str, Any] = {"now": now, "user_id": user_id, "sid": sid}
        if refresh_token_hash is not None:
            condition = f"({condition} OR refresh_token_hash = :refresh_hash)"
            params["refresh_hash"] = refresh_token_hash
        async with self._session_factory()() as db:
            async with db.begin():
                await db.execute(
                    text(
                        "UPDATE auth_sessions SET revoked_at = :now, revoke_reason = 'logout' "
                        f"WHERE user_id = :user_id AND revoked_at IS NULL AND {condition}"
                    ),
                    params,
                )

    async def logout_all(self, *, user_id: int, now: datetime) -> None:
        async with self._session_factory()() as db:
            async with db.begin():
                await db.execute(
                    text(
                        "UPDATE auth_sessions SET revoked_at = :now, revoke_reason = 'logout_all' "
                        "WHERE user_id = :user_id AND revoked_at IS NULL"
                    ),
                    {"now": now, "user_id": user_id},
                )
                await db.execute(
                    text(
                        "UPDATE users SET token_version = token_version + 1, updated_at = :now " "WHERE id = :user_id"
                    ),
                    {"now": now, "user_id": user_id},
                )
