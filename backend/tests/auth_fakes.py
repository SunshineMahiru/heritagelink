"""认证 Service 测试用内存 Store 与可推进时钟。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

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


class MutableClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now = self.now + timedelta(**kwargs)


class InMemoryAuthStore(AuthStore):
    """与 SqlAlchemyAuthStore 语义一致的内存实现，覆盖认证全部持久化分支。"""

    def __init__(self) -> None:
        self.users: dict[int, UserRecord] = {}
        self.inheritor_profiles: dict[int, InheritorProfileRecord] = {}
        self.buyer_profiles: dict[int, BuyerProfileRecord] = {}
        self.challenges: dict[int, ChallengeRecord] = {}
        self.sessions: dict[int, SessionRecord] = {}
        self._next_user_id = 1
        self._next_challenge_id = 1
        self._next_session_id = 1

    def _find_user(self, field: str, value: str) -> UserRecord | None:
        for user in self.users.values():
            if getattr(user, field) == value:
                return user
        return None

    async def find_user_by_identifier(self, kind: str, value: str) -> UserRecord | None:
        return self._find_user(kind, value)

    async def get_user(self, user_id: int) -> UserRecord | None:
        return self.users.get(user_id)

    async def is_session_active(self, *, user_id: int, sid: str) -> bool:
        return any(
            item.user_id == user_id and item.sid == sid and item.revoked_at is None for item in self.sessions.values()
        )

    async def identifier_exists(self, field: str, value: str) -> bool:
        return self._find_user(field, value) is not None

    async def get_inheritor_profile(self, user_id: int) -> InheritorProfileRecord | None:
        return self.inheritor_profiles.get(user_id)

    async def get_buyer_profile(self, user_id: int) -> BuyerProfileRecord | None:
        return self.buyer_profiles.get(user_id)

    async def update_inheritor_profile(self, user_id: int, changes: dict[str, Any]) -> InheritorProfileRecord | None:
        current = self.inheritor_profiles.get(user_id)
        if current is None:
            return None
        updated = replace(current, **changes)
        self.inheritor_profiles[user_id] = updated
        return updated

    async def update_buyer_profile(self, user_id: int, changes: dict[str, Any]) -> BuyerProfileRecord | None:
        current = self.buyer_profiles.get(user_id)
        if current is None:
            return None
        updated = replace(current, **changes)
        self.buyer_profiles[user_id] = updated
        return updated

    async def find_reusable_challenge(
        self, target_type: str, target: str, purpose: str, now: datetime
    ) -> ChallengeRecord | None:
        candidates = [
            item
            for item in self.challenges.values()
            if item.target_type == target_type
            and item.target == target
            and item.purpose == purpose
            and item.consumed_at is None
            and item.failed_attempts < 5
            and item.expires_at > now
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda item: (item.created_at, item.id))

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
        record = ChallengeRecord(
            id=self._next_challenge_id,
            target_type=target_type,
            target=target,
            purpose=purpose,
            code_hash=code_hash,
            expires_at=expires_at,
            failed_attempts=0,
            consumed_at=None,
            created_at=created_at,
        )
        self._next_challenge_id += 1
        self.challenges[record.id] = record
        return record

    def _insert_session(self, user_id: int, session: NewSession) -> SessionRecord:
        record = SessionRecord(
            id=self._next_session_id,
            sid=session.sid,
            user_id=user_id,
            refresh_token_hash=session.refresh_token_hash,
            token_family_id=session.token_family_id,
            parent_id=session.parent_id,
            expires_at=session.expires_at,
            absolute_expires_at=session.absolute_expires_at,
            revoked_at=None,
            revoke_reason=None,
            user_agent=session.user_agent,
        )
        self._next_session_id += 1
        self.sessions[record.id] = record
        return record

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
        challenge = self.challenges.get(challenge_id)
        if challenge is None:
            return RegisterResult(RegisterStatus.NOT_FOUND)
        if challenge.target_type != target_type or challenge.target != target or challenge.purpose != purpose:
            return RegisterResult(RegisterStatus.TARGET_MISMATCH)
        if challenge.consumed_at is not None:
            return RegisterResult(RegisterStatus.CONSUMED)
        if challenge.expires_at <= now:
            return RegisterResult(RegisterStatus.EXPIRED)
        if challenge.failed_attempts >= 5:
            return RegisterResult(RegisterStatus.LOCKED)
        if challenge.code_hash != code_hash:
            self.challenges[challenge_id] = replace(challenge, failed_attempts=challenge.failed_attempts + 1)
            return RegisterResult(RegisterStatus.CODE_MISMATCH)

        for field in ("username", "phone", "email"):
            value = getattr(user, field)
            if value is not None and await self.identifier_exists(field, value):
                return RegisterResult(RegisterStatus.DUPLICATE, duplicate_field=field)

        user_record = UserRecord(
            id=self._next_user_id,
            username=user.username,
            email=user.email,
            phone=user.phone,
            password_hash=user.password_hash,
            role=user.role,
            avatar_url=None,
            is_active=True,
            is_verified=user.is_verified,
            token_version=0,
            last_login_at=None,
            disabled_at=None,
            disable_reason=None,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )
        self._next_user_id += 1
        self.users[user_record.id] = user_record
        if inheritor_profile is not None:
            self.inheritor_profiles[user_record.id] = InheritorProfileRecord(
                user_id=user_record.id,
                real_name=inheritor_profile.real_name,
                craft_types=list(inheritor_profile.craft_types),
                sub_types=list(inheritor_profile.sub_types),
                region=inheritor_profile.region,
                bio=inheritor_profile.bio,
                studio_name=inheritor_profile.studio_name,
                years_exp=inheritor_profile.years_exp,
                awards=list(inheritor_profile.awards),
                cert_status=inheritor_profile.cert_status,
                is_certified=inheritor_profile.is_certified,
                cert_level=inheritor_profile.cert_level,
            )
        if buyer_profile is not None:
            self.buyer_profiles[user_record.id] = BuyerProfileRecord(
                user_id=user_record.id,
                company_name=buyer_profile.company_name,
                buyer_type=buyer_profile.buyer_type,
                interested_crafts=list(buyer_profile.interested_crafts),
                budget_min=buyer_profile.budget_min,
                budget_max=buyer_profile.budget_max,
                bio=buyer_profile.bio,
            )
        self._insert_session(user_record.id, session)
        self.challenges[challenge_id] = replace(challenge, consumed_at=now)
        return RegisterResult(RegisterStatus.OK, user=user_record)

    async def login_success(self, user_id: int, session: NewSession, now: datetime) -> SessionRecord:
        user = self.users[user_id]
        self.users[user_id] = replace(user, last_login_at=now, updated_at=now)
        return self._insert_session(user_id, session)

    async def rotate_session(
        self,
        *,
        old_refresh_token_hash: str,
        new_session: NewSession,
        now: datetime,
    ) -> RotateResult:
        old = next(
            (item for item in self.sessions.values() if item.refresh_token_hash == old_refresh_token_hash),
            None,
        )
        if old is None:
            return RotateResult(RotateStatus.INVALID)
        if old.revoked_at is not None:
            if old.revoke_reason == "rotated":
                for session_id, item in list(self.sessions.items()):
                    if item.token_family_id == old.token_family_id and item.revoked_at is None:
                        self.sessions[session_id] = replace(item, revoked_at=now, revoke_reason="reuse_detected")
                return RotateResult(RotateStatus.REUSE_DETECTED)
            return RotateResult(RotateStatus.INVALID)
        if old.expires_at <= now or old.absolute_expires_at <= now:
            self.sessions[old.id] = replace(old, revoked_at=now, revoke_reason="other")
            return RotateResult(RotateStatus.EXPIRED)
        user = self.users.get(old.user_id)
        if user is None or not user.is_active:
            self.sessions[old.id] = replace(old, revoked_at=now, revoke_reason="admin_disabled")
            return RotateResult(RotateStatus.USER_DISABLED)
        self.sessions[old.id] = replace(old, revoked_at=now, revoke_reason="rotated")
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
        new_record = self._insert_session(old.user_id, rotated)
        return RotateResult(RotateStatus.OK, user=user, session=new_record)

    async def revoke_sessions_for_logout(
        self,
        *,
        user_id: int,
        sid: str,
        refresh_token_hash: str | None,
        now: datetime,
    ) -> None:
        for session_id, item in list(self.sessions.items()):
            if item.user_id != user_id or item.revoked_at is not None:
                continue
            if item.sid == sid or (refresh_token_hash and item.refresh_token_hash == refresh_token_hash):
                self.sessions[session_id] = replace(item, revoked_at=now, revoke_reason="logout")

    async def logout_all(self, *, user_id: int, now: datetime) -> None:
        for session_id, item in list(self.sessions.items()):
            if item.user_id == user_id and item.revoked_at is None:
                self.sessions[session_id] = replace(item, revoked_at=now, revoke_reason="logout_all")
        user = self.users.get(user_id)
        if user is not None:
            self.users[user_id] = replace(user, token_version=user.token_version + 1, updated_at=now)
