"""认证接口自动化用例（P4-03，AC-01）：正常、参数异常、权限异常与限流。

依据接口规范 v1.3 第 1.4/1.5/1.7/2.2~2.7/13 节；错误码断言到 ``code``，字段错误断言 ``errors[].field``。
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from api_support import ApiEnv
from fastapi.testclient import TestClient

from app.core.security import REFRESH_COOKIE_NAME
from tests.auth_support import (
    TEST_ORIGIN,
    clearing_cookies,
    refresh_token_from,
    register_buyer,
    register_inheritor,
    request_code,
    stub_code,
)


@pytest.fixture()
def env():
    environment = ApiEnv()
    yield environment
    environment.close()


def _inheritor_body(**overrides) -> dict:
    payload = {
        "role": "inheritor",
        "username": "artist_01",
        "password": "Craft2026",
        "phone": "13800138000",
        "challenge_id": 1,
        "verification_code": "000000",
        "real_name": "张三",
        "craft_types": ["ceramic", "embroidery"],
        "sub_types": ["blue_and_white", "su_xiu"],
        "region": "江西景德镇",
        "studio_name": "景德镇工作室",
        "years_exp": 12,
        "bio": "从事青花瓷创作",
        "awards": ["省级非遗传承人"],
    }
    payload.update(overrides)
    return payload


def _buyer_body(**overrides) -> dict:
    payload = {
        "role": "buyer",
        "username": "buyer_01",
        "password": "Craft2026",
        "email": "buyer01@example.com",
        "challenge_id": 1,
        "verification_code": "000000",
        "buyer_type": "collector",
        "interested_crafts": ["ceramic"],
        "company_name": "青瓷研究所",
        "budget_range": "5000-12000",
        "bio": None,
    }
    payload.update(overrides)
    return payload


def _post_with_refresh(env: ApiEnv, url: str, token: str | None, *, origin: str | None = TEST_ORIGIN):
    client = env.auth.new_client()
    try:
        headers = {"Origin": origin} if origin is not None else {}
        cookies = {REFRESH_COOKIE_NAME: token} if token is not None else {}
        return client.post(url, headers=headers, cookies=cookies)
    finally:
        client.close()


def _wrong_code(code: str) -> str:
    return "000000" if code != "000000" else "111111"


# ---------------------------------------------------------------------------
# 发送验证码
# ---------------------------------------------------------------------------
def test_auth_send_code_ok(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/v1/auth/verification-codes",
        json={"target_type": "phone", "target": "13800138000", "purpose": "register"},
        headers={"X-Request-ID": "req-code-001"},
    )
    assert response.status_code == 202
    assert response.headers["X-Request-ID"] == "req-code-001"
    assert response.headers["X-RateLimit-Limit"]
    body = response.json()
    assert body["code"] == 0 and body["message"] == "success"
    assert body["request_id"] == "req-code-001"
    data = body["data"]
    assert isinstance(data["challenge_id"], int) and data["challenge_id"] > 0
    assert data["target_type"] == "phone"
    assert data["target_masked"] == "138****8000"
    assert data["expires_in"] == 300 and data["resend_after"] == 60
    # 验证码只经测试通道可取，不出现在响应中
    code = env.auth.verification_channel.latest_code(target_type="phone", target="13800138000")
    assert code is not None and code not in response.text


def test_auth_send_code_email_normalized_and_masked(env: ApiEnv) -> None:
    response = request_code(env.client, "email", "User@Example.COM")
    assert response.status_code == 202
    data = response.json()["data"]
    assert data["target_masked"] == "u***@example.com"
    assert env.store.challenges[data["challenge_id"]].target == "user@example.com"


def test_auth_send_code_invalid_target_type(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/v1/auth/verification-codes",
        json={"target_type": "fax", "target": "13800138000", "purpose": "register"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert any(item["field"] == "body.target_type" for item in response.json()["errors"])


def test_auth_send_code_invalid_phone_format(env: ApiEnv) -> None:
    response = request_code(env.client, "phone", "12345")
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert response.json()["errors"]


def test_auth_send_code_extra_field_rejected(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/v1/auth/verification-codes",
        json={"target_type": "phone", "target": "13800138000", "purpose": "register", "unexpected": 1},
    )
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert any(item["code"] == "extra_forbidden" for item in response.json()["errors"])


def test_auth_send_code_to_registered_target_conflict(env: ApiEnv) -> None:
    assert register_buyer(env.client).status_code == 201
    duplicate = request_code(env.client, "email", "buyer01@example.com")
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == 40902
    assert duplicate.json()["errors"] == []


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------
def test_auth_register_inheritor_ok(env: ApiEnv) -> None:
    response = register_inheritor(env.client)
    assert response.status_code == 201
    body = response.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["token_type"] == "Bearer" and data["expires_in"] == 900 and data["access_token"]
    user = data["user"]
    assert user["username"] == "artist_01" and user["role"] == "inheritor"
    assert user["phone"] == "138****8000" and user["email"] is None
    assert user["is_active"] is True and user["is_verified"] is True
    assert user["cert_status"] == "verified"
    assert "password" not in response.text
    code = env.auth.verification_channel.latest_code(target_type="phone", target="13800138000")
    assert code is not None and code not in response.text
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 3
    assert all("HttpOnly" in item and "Secure" in item for item in cookies)


def test_auth_register_buyer_ok_and_me(env: ApiEnv) -> None:
    response = register_buyer(env.client)
    assert response.status_code == 201
    data = response.json()["data"]
    assert data["user"]["role"] == "buyer"
    assert data["user"]["cert_status"] is None
    assert data["user"]["email"] == "b***@example.com"
    assert "buyer01@example.com" not in response.text
    me = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {data['access_token']}"})
    assert me.status_code == 200
    assert me.json()["data"]["buyer_profile"]["buyer_type"] == "collector"
    assert me.json()["data"]["inheritor_profile"] is None


@pytest.mark.parametrize(
    "password",
    ["short1", "12345678", "Craft 2026", "abcdefgh"],
)
def test_auth_register_invalid_password(env: ApiEnv, password: str) -> None:
    response = env.client.post("/api/v1/auth/register", json=_inheritor_body(password=password))
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert any(item["field"].endswith(".password") for item in response.json()["errors"])


def test_auth_register_missing_username(env: ApiEnv) -> None:
    body = _buyer_body()
    body.pop("username")
    response = env.client.post("/api/v1/auth/register", json=body)
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert any(item["field"].endswith("username") for item in response.json()["errors"])


def test_auth_register_missing_role_specific_field(env: ApiEnv) -> None:
    body = _buyer_body()
    body.pop("buyer_type")
    response = env.client.post("/api/v1/auth/register", json=body)
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert any(item["field"].endswith("buyer_type") for item in response.json()["errors"])


def test_auth_register_admin_role_rejected(env: ApiEnv) -> None:
    response = env.client.post("/api/v1/auth/register", json={"role": "admin", "username": "root_01"})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == 40001
    assert isinstance(body["errors"], list) and body["errors"]


def test_auth_register_inheritor_with_email_rejected(env: ApiEnv) -> None:
    body = _inheritor_body(phone=None, email="artist01@example.com")
    response = env.client.post("/api/v1/auth/register", json=body)
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert response.json()["errors"]


def test_auth_register_duplicate_username_conflict(env: ApiEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    env.client.cookies.clear()
    duplicate = register_inheritor(env.client, phone="13900139000")
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == 40902
    assert duplicate.json()["message"] == "该用户名已注册"


def test_auth_register_wrong_verification_code(env: ApiEnv) -> None:
    sent = request_code(env.client, "phone", "13800138000")
    challenge_id = sent.json()["data"]["challenge_id"]
    code = stub_code(env.client, "phone", "13800138000")
    response = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_body(challenge_id=challenge_id, verification_code=_wrong_code(code)),
    )
    assert response.status_code == 400
    assert response.json()["code"] == 40004
    assert response.json()["errors"] == []


def test_auth_register_expired_verification_code(env: ApiEnv) -> None:
    sent = request_code(env.client, "phone", "13800138000")
    challenge_id = sent.json()["data"]["challenge_id"]
    code = stub_code(env.client, "phone", "13800138000")
    env.clock.advance(seconds=301)
    response = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_body(challenge_id=challenge_id, verification_code=code),
    )
    assert response.status_code == 400
    assert response.json()["code"] == 40004


def test_auth_register_verbatim_code_not_in_response(env: ApiEnv) -> None:
    sent = request_code(env.client, "phone", "13800138000")
    data = sent.json()["data"]
    code = stub_code(env.client, "phone", "13800138000")
    assert len(code) == 6 and code.isdigit()
    assert code not in sent.text
    assert env.store.challenges[data["challenge_id"]].code_hash != code


# ---------------------------------------------------------------------------
# 登录
# ---------------------------------------------------------------------------
def test_auth_login_by_username_and_phone_ok(env: ApiEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    env.client.cookies.clear()
    for identifier in ("artist_01", "13800138000"):
        response = env.client.post("/api/v1/auth/login", json={"identifier": identifier, "password": "Craft2026"})
        assert response.status_code == 200
        assert response.json()["data"]["token_type"] == "Bearer"
        assert response.json()["data"]["user"]["username"] == "artist_01"
        assert refresh_token_from(response)


def test_auth_login_wrong_password_and_unknown_user_unified(env: ApiEnv) -> None:
    assert register_buyer(env.client).status_code == 201
    env.client.cookies.clear()
    wrong_password = env.client.post("/api/v1/auth/login", json={"identifier": "buyer_01", "password": "WrongPass1"})
    unknown_user = env.client.post("/api/v1/auth/login", json={"identifier": "no_such_user", "password": "WrongPass1"})
    assert wrong_password.status_code == unknown_user.status_code == 400
    assert wrong_password.json()["code"] == unknown_user.json()["code"] == 40005
    assert wrong_password.json()["message"] == unknown_user.json()["message"]
    assert wrong_password.json()["errors"] == []


def test_auth_login_disabled_account(env: ApiEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    env.client.cookies.clear()
    env.store.users[1] = replace(env.store.users[1], is_active=False)
    response = env.client.post("/api/v1/auth/login", json={"identifier": "artist_01", "password": "Craft2026"})
    assert response.status_code == 401
    assert response.json()["code"] == 40103


def test_auth_login_invalid_password_parameter(env: ApiEnv) -> None:
    response = env.client.post("/api/v1/auth/login", json={"identifier": "artist_01", "password": "short"})
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert any(item["field"] == "body.password" for item in response.json()["errors"])


def test_auth_login_ip_rate_limit_returns_retry_after(env: ApiEnv) -> None:
    for index in range(10):
        response = env.client.post(
            "/api/v1/auth/login", json={"identifier": f"ghost_{index}", "password": "WrongPass1"}
        )
        assert response.status_code == 400
    blocked = env.client.post("/api/v1/auth/login", json={"identifier": "ghost_10", "password": "WrongPass1"})
    assert blocked.status_code == 429
    assert blocked.json()["code"] == 42901
    assert int(blocked.headers["Retry-After"]) >= 1
    env.clock.advance(seconds=61)
    allowed = env.client.post("/api/v1/auth/login", json={"identifier": "ghost_10", "password": "WrongPass1"})
    assert allowed.status_code == 400


def test_auth_login_identifier_failure_quota(env: ApiEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    env.client.cookies.clear()

    async def fill_failures() -> None:
        for _ in range(10):
            await env.auth.limiter.consume("auth:login:id:artist_01", 10, 60)

    asyncio.run(fill_failures())
    blocked = env.client.post("/api/v1/auth/login", json={"identifier": "artist_01", "password": "WrongPass1"})
    assert blocked.status_code == 429
    assert blocked.json()["code"] == 42901


# ---------------------------------------------------------------------------
# 当前用户与 Token 校验（权限异常）
# ---------------------------------------------------------------------------
def test_auth_me_missing_token(env: ApiEnv) -> None:
    response = env.client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == 40101
    assert response.json()["errors"] == []


@pytest.mark.parametrize(
    "header",
    ["Token abc.def.ghi", "Bearer not-a-jwt", "Bearer "],
)
def test_auth_me_invalid_token(env: ApiEnv, header: str) -> None:
    response = env.client.get("/api/v1/auth/me", headers={"Authorization": header})
    assert response.status_code == 401
    assert response.json()["code"] == 40102


def test_auth_me_expired_token(env: ApiEnv) -> None:
    assert register_buyer(env.client).status_code == 201
    env.client.cookies.clear()
    login = env.client.post("/api/v1/auth/login", json={"identifier": "buyer_01", "password": "Craft2026"})
    token = login.json()["data"]["access_token"]
    env.clock.advance(minutes=16)
    response = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.json()["code"] == 40101


def test_auth_me_disabled_account(env: ApiEnv) -> None:
    assert register_buyer(env.client).status_code == 201
    env.client.cookies.clear()
    login = env.client.post("/api/v1/auth/login", json={"identifier": "buyer_01", "password": "Craft2026"})
    access = login.json()["data"]["access_token"]
    env.store.users[1] = replace(env.store.users[1], is_active=False)
    response = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert response.status_code == 401
    assert response.json()["code"] == 40103


# ---------------------------------------------------------------------------
# 刷新与登出
# ---------------------------------------------------------------------------
def test_auth_refresh_rotates_and_replay_revokes_family(env: ApiEnv) -> None:
    registered = register_buyer(env.client)
    token_1 = refresh_token_from(registered)
    access_1 = registered.json()["data"]["access_token"]
    rotated = _post_with_refresh(env, "/api/v1/auth/refresh", token_1)
    assert rotated.status_code == 200
    token_2 = refresh_token_from(rotated)
    assert token_2 != token_1
    assert rotated.json()["data"]["access_token"] != access_1

    replay = _post_with_refresh(env, "/api/v1/auth/refresh", token_1)
    assert replay.status_code == 401
    assert replay.json()["code"] == 40102
    assert clearing_cookies(replay)
    after_family = _post_with_refresh(env, "/api/v1/auth/refresh", token_2)
    assert after_family.status_code == 401
    assert after_family.json()["code"] == 40102


def test_auth_refresh_missing_cookie_and_bad_origin(env: ApiEnv) -> None:
    registered = register_buyer(env.client)
    token = refresh_token_from(registered)
    missing = _post_with_refresh(env, "/api/v1/auth/refresh", None)
    assert missing.status_code == 401
    assert missing.json()["code"] == 40102
    bad_origin = _post_with_refresh(env, "/api/v1/auth/refresh", token, origin="http://evil.example")
    assert bad_origin.status_code == 403
    assert bad_origin.json()["code"] == 40301


def test_auth_logout_revokes_access_and_is_repeatable(env: ApiEnv) -> None:
    registered = register_buyer(env.client)
    access = registered.json()["data"]["access_token"]
    refresh = refresh_token_from(registered)
    headers = {"Authorization": f"Bearer {access}", "Origin": TEST_ORIGIN}
    logout = env.client.post("/api/v1/auth/logout", headers=headers, cookies={REFRESH_COOKIE_NAME: refresh})
    assert logout.status_code == 204
    assert logout.content == b""
    assert len(clearing_cookies(logout)) == 3
    after = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert after.status_code == 401
    assert after.json()["code"] == 40102
    again = env.client.post("/api/v1/auth/logout", headers=headers)
    assert again.status_code == 204
    refresh_after = _post_with_refresh(env, "/api/v1/auth/refresh", refresh)
    assert refresh_after.status_code == 401
    assert refresh_after.json()["code"] == 40102


def test_auth_logout_permission_and_origin_errors(env: ApiEnv) -> None:
    registered = register_buyer(env.client)
    access = registered.json()["data"]["access_token"]
    unauth = env.client.post("/api/v1/auth/logout", headers={"Origin": TEST_ORIGIN})
    assert unauth.status_code == 401
    assert unauth.json()["code"] == 40101
    bad_origin = env.client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {access}", "Origin": "http://evil.example"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["code"] == 40301


def test_auth_logout_all_invalidates_all_sessions(env: ApiEnv) -> None:
    registered = register_buyer(env.client)
    access_a = registered.json()["data"]["access_token"]
    other = env.auth.new_client()
    try:
        login = other.post("/api/v1/auth/login", json={"identifier": "buyer_01", "password": "Craft2026"})
        assert login.status_code == 200
        access_b = login.json()["data"]["access_token"]
    finally:
        other.close()
    logout_all = env.client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {access_a}", "Origin": TEST_ORIGIN},
    )
    assert logout_all.status_code == 204
    assert logout_all.content == b""
    for token in (access_a, access_b):
        response = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
        assert response.json()["code"] == 40102
    repeat = env.client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {access_a}", "Origin": TEST_ORIGIN},
    )
    assert repeat.status_code == 204
    assert env.store.users[1].token_version == 1


# ---------------------------------------------------------------------------
# 请求格式与依赖不可用
# ---------------------------------------------------------------------------
def test_auth_malformed_json_and_duplicate_keys(env: ApiEnv) -> None:
    malformed = env.client.post(
        "/api/v1/auth/login",
        content=b'{"identifier": "user_01", ',
        headers={"Content-Type": "application/json"},
    )
    assert malformed.status_code == 400
    assert malformed.json()["code"] == 40002
    duplicate = env.client.post(
        "/api/v1/auth/login",
        content=b'{"identifier": "a", "identifier": "b", "password": "Craft2026"}',
        headers={"Content-Type": "application/json"},
    )
    assert duplicate.status_code == 400
    assert duplicate.json()["code"] == 40002


def test_auth_requires_database_available(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/verification-codes",
        json={"target_type": "phone", "target": "13800138000", "purpose": "register"},
    )
    assert response.status_code == 503
    assert response.json()["code"] == 50301
    assert response.json()["errors"] == []
