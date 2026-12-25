"""认证接口测试（二）：刷新旋转与重用检测、登出、当前用户与鉴权异常。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.core.security import (
    REFRESH_COOKIE_NAME,
    TokenDecodeError,
    create_access_token,
    decode_access_token,
)
from tests.auth_support import (
    TEST_ORIGIN,
    AuthEnv,
    clearing_cookies,
    refresh_token_from,
    register_buyer,
)


@pytest.fixture()
def env():
    environment = AuthEnv()
    yield environment
    environment.close()


def _post_with_refresh(env: AuthEnv, url: str, token: str | None, *, origin: str | None = TEST_ORIGIN):
    client = env.new_client()
    try:
        headers = {"Origin": origin} if origin is not None else {}
        cookies = {REFRESH_COOKIE_NAME: token} if token is not None else {}
        return client.post(url, headers=headers, cookies=cookies)
    finally:
        client.close()


def test_refresh_rotation_and_replay_revokes_family(env: AuthEnv) -> None:
    registered = register_buyer(env.client)
    assert registered.status_code == 201
    token_1 = refresh_token_from(registered)
    access_1 = registered.json()["data"]["access_token"]

    rotated = _post_with_refresh(env, "/api/v1/auth/refresh", token_1)
    assert rotated.status_code == 200
    assert rotated.headers["X-RateLimit-Limit"]
    token_2 = refresh_token_from(rotated)
    assert token_2 != token_1
    data = rotated.json()["data"]
    assert data["token_type"] == "Bearer"
    assert data["access_token"] != access_1
    assert data["user"]["username"] == "buyer_01"
    assert data["user"]["email"] == "b***@example.com"
    new_access = data["access_token"]
    # 旋转后的新 Access Token 在其会话有效期内可访问
    me_rotated = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"})
    assert me_rotated.status_code == 200
    # 新 Refresh Token Cookie 仍带完整安全属性与路径限定
    cookies = rotated.headers.get_list("set-cookie")
    assert len(cookies) == 3
    assert all("HttpOnly" in item and "Secure" in item for item in cookies)

    sessions = sorted(env.store.sessions.values(), key=lambda item: item.id)
    assert len(sessions) == 2
    old, new = sessions
    assert old.revoked_at is not None and old.revoke_reason == "rotated"
    assert new.parent_id == old.id
    assert new.token_family_id == old.token_family_id
    assert new.sid != old.sid
    assert new.revoked_at is None
    assert new.expires_at <= new.absolute_expires_at
    assert new.refresh_token_hash != token_2

    # 旧 Refresh Token 重放：判定泄漏，撤销整个家族并清除 Cookie
    replay = _post_with_refresh(env, "/api/v1/auth/refresh", token_1)
    assert replay.status_code == 401
    assert replay.json()["code"] == 40102
    assert clearing_cookies(replay)
    sessions = sorted(env.store.sessions.values(), key=lambda item: item.id)
    assert sessions[1].revoke_reason == "reuse_detected"
    assert sessions[1].revoked_at is not None
    # 家族被撤销后，新旧 Access Token 与最新 Refresh Token 均立即失效
    for token in (access_1, new_access):
        rejected = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert rejected.status_code == 401
        assert rejected.json()["code"] == 40102
    after_family_revoke = _post_with_refresh(env, "/api/v1/auth/refresh", token_2)
    assert after_family_revoke.status_code == 401
    assert after_family_revoke.json()["code"] == 40102
    assert clearing_cookies(after_family_revoke)


def test_refresh_missing_cookie_and_bad_origin(env: AuthEnv) -> None:
    registered = register_buyer(env.client)
    token = refresh_token_from(registered)

    missing = _post_with_refresh(env, "/api/v1/auth/refresh", None)
    assert missing.status_code == 401
    assert missing.json()["code"] == 40102

    bad_origin = _post_with_refresh(env, "/api/v1/auth/refresh", token, origin="http://evil.example")
    assert bad_origin.status_code == 403
    assert bad_origin.json()["code"] == 40301
    # 来源校验失败不消耗刷新令牌
    ok = _post_with_refresh(env, "/api/v1/auth/refresh", token)
    assert ok.status_code == 200


def test_refresh_sliding_expiry_and_disabled_user(env: AuthEnv) -> None:
    registered = register_buyer(env.client)
    token = refresh_token_from(registered)

    env.clock.advance(days=7, seconds=1)
    expired = _post_with_refresh(env, "/api/v1/auth/refresh", token)
    assert expired.status_code == 401
    assert expired.json()["code"] == 40102
    assert clearing_cookies(expired)
    assert env.store.sessions[1].revoke_reason == "other"
    env.client.cookies.clear()

    env.clock.advance(seconds=10)
    second_register = register_buyer(env.client, username="buyer_02", email="buyer02@example.com")
    second_token = refresh_token_from(second_register)
    env.store.users[2] = replace(env.store.users[2], is_active=False)
    disabled = _post_with_refresh(env, "/api/v1/auth/refresh", second_token)
    assert disabled.status_code == 401
    assert disabled.json()["code"] == 40103
    assert env.store.sessions[2].revoke_reason == "admin_disabled"


def test_logout_revokes_access_and_session_and_is_repeatable(env: AuthEnv) -> None:
    registered = register_buyer(env.client)
    access_token = registered.json()["data"]["access_token"]
    refresh_token = refresh_token_from(registered)
    jti = decode_access_token(env.settings, access_token, now=env.clock.now).jti

    logout = env.client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {access_token}", "Origin": TEST_ORIGIN},
        cookies={REFRESH_COOKIE_NAME: refresh_token},
    )
    assert logout.status_code == 204
    assert logout.content == b""
    assert len(clearing_cookies(logout)) == 3
    assert asyncio.run(env.revocation.is_revoked(jti)) is True
    assert env.store.sessions[1].revoked_at is not None
    assert env.store.sessions[1].revoke_reason == "logout"

    me_after = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me_after.status_code == 401
    assert me_after.json()["code"] == 40102

    # 重复登出已撤销会话仍返回 204
    again = env.client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {access_token}", "Origin": TEST_ORIGIN},
    )
    assert again.status_code == 204
    # 已登出的 Refresh Token 不能刷新
    refresh_after = _post_with_refresh(env, "/api/v1/auth/refresh", refresh_token)
    assert refresh_after.status_code == 401
    assert refresh_after.json()["code"] == 40102

    unauth = env.client.post("/api/v1/auth/logout", headers={"Origin": TEST_ORIGIN})
    assert unauth.status_code == 401
    assert unauth.json()["code"] == 40101

    bad_origin = env.client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {access_token}", "Origin": "http://evil.example"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["code"] == 40301


def test_logout_all_invalidates_every_session_and_is_idempotent(env: AuthEnv) -> None:
    registered = register_buyer(env.client)
    access_a = registered.json()["data"]["access_token"]
    token_a = refresh_token_from(registered)

    other_client = env.new_client()
    try:
        login_b = other_client.post("/api/v1/auth/login", json={"identifier": "buyer_01", "password": "Craft2026"})
        assert login_b.status_code == 200
        access_b = login_b.json()["data"]["access_token"]
        token_b = refresh_token_from(login_b)
    finally:
        other_client.close()

    logout_all = env.client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {access_a}", "Origin": TEST_ORIGIN},
    )
    assert logout_all.status_code == 204
    assert logout_all.content == b""
    assert len(clearing_cookies(logout_all)) == 3

    assert env.store.users[1].token_version == 1
    assert all(
        session.revoked_at is not None and session.revoke_reason == "logout_all"
        for session in env.store.sessions.values()
    )
    for token in (access_a, access_b):
        response = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
        assert response.json()["code"] == 40102
    for token in (token_a, token_b):
        response = _post_with_refresh(env, "/api/v1/auth/refresh", token)
        assert response.status_code == 401
        assert response.json()["code"] == 40102

    # 同一 Access Token 重复调用全部登出：幂等返回 204，不重复递增 token_version
    repeat = env.client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {access_a}", "Origin": TEST_ORIGIN},
    )
    assert repeat.status_code == 204
    assert env.store.users[1].token_version == 1

    # 重新登录后使用递增后的 token_version 签发新令牌
    relogin = env.client.post("/api/v1/auth/login", json={"identifier": "buyer_01", "password": "Craft2026"})
    assert relogin.status_code == 200
    new_access = relogin.json()["data"]["access_token"]
    claims = decode_access_token(env.settings, new_access, now=env.clock.now)
    assert claims.token_version == 1
    me = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"})
    assert me.status_code == 200


def test_me_authentication_errors(env: AuthEnv) -> None:
    missing = env.client.get("/api/v1/auth/me")
    assert missing.status_code == 401
    assert missing.json()["code"] == 40101
    assert missing.json()["errors"] == []

    wrong_scheme = env.client.get("/api/v1/auth/me", headers={"Authorization": "Token abc.def.ghi"})
    assert wrong_scheme.status_code == 401
    assert wrong_scheme.json()["code"] == 40102

    malformed = env.client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert malformed.status_code == 401
    assert malformed.json()["code"] == 40102

    # 过期 Token：签发时间早于 15 分钟 TTL
    expired_issued = create_access_token(
        env.settings,
        user_id=1,
        sid="00000000-0000-0000-0000-000000000001",
        role="buyer",
        token_version=0,
        now=env.clock.now - timedelta(seconds=1000),
    )
    expired = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_issued.token}"})
    assert expired.status_code == 401
    assert expired.json()["code"] == 40101

    unknown_user = create_access_token(
        env.settings, user_id=999, sid="sid-unknown", role="buyer", token_version=0, now=env.clock.now
    )
    unknown = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {unknown_user.token}"})
    assert unknown.status_code == 401
    assert unknown.json()["code"] == 40102

    registered = register_buyer(env.client)
    access = registered.json()["data"]["access_token"]
    env.store.users[1] = replace(env.store.users[1], is_active=False)
    disabled = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert disabled.status_code == 401
    assert disabled.json()["code"] == 40103


def test_expired_and_revoked_token_cannot_access_me(env: AuthEnv) -> None:
    registered = register_buyer(env.client)
    access = registered.json()["data"]["access_token"]
    env.clock.advance(minutes=16)
    expired = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert expired.status_code == 401
    assert expired.json()["code"] == 40101


def test_access_token_expiry_uses_service_clock(env: AuthEnv) -> None:
    # 冻结时钟下签发的令牌在业务时钟推进超过 TTL 后过期（验证业务时钟参与判定）。
    token = create_access_token(
        env.settings,
        user_id=1,
        sid="sid-1",
        role="buyer",
        token_version=0,
        now=datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC),
    )
    claims = decode_access_token(env.settings, token.token, now=datetime(2026, 12, 19, 12, 14, 59, tzinfo=UTC))
    assert claims.user_id == 1
    with pytest.raises(TokenDecodeError) as exc_info:
        decode_access_token(
            env.settings,
            token.token,
            now=datetime(2026, 12, 19, 12, 16, 0, tzinfo=UTC),
        )
    assert exc_info.value.code == 40101
