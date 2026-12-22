"""认证接口测试（一）：验证码、注册、登录与错误响应格式。"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_auth_service
from app.core.config import Settings
from app.core.rate_limit import InMemoryRateLimiter
from app.core.security import REFRESH_COOKIE_NAME, InMemoryRevocationStore, sha256_hex
from app.main import create_app
from app.services.auth import AuthService
from tests.auth_fakes import InMemoryAuthStore, MutableClock

TEST_ORIGIN = "http://localhost:5173"


class AuthEnv:
    def __init__(self) -> None:
        self.clock = MutableClock()
        self.settings = Settings(
            _env_file=None,
            app_env="test",
            cors_origins=TEST_ORIGIN,
            jwt_secret_key="test-secret-key-for-auth-api-tests",
        )
        self.store = InMemoryAuthStore()
        self.limiter = InMemoryRateLimiter(clock=lambda: self.clock.now.timestamp())
        self.revocation = InMemoryRevocationStore()
        self.app = create_app(self.settings)
        self.channel = self.app.state.verification_channel
        self.service = AuthService(
            settings=self.settings,
            store=self.store,
            limiter=self.limiter,
            revocation=self.revocation,
            clock=self.clock,
            verification_channel=self.channel,
        )
        self.app.dependency_overrides[get_auth_service] = lambda: self.service
        self.client = TestClient(self.app)

    def close(self) -> None:
        self.client.close()


@pytest.fixture()
def env():
    environment = AuthEnv()
    yield environment
    environment.close()


def _buyer_payload(**overrides) -> dict:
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


def _inheritor_payload(**overrides) -> dict:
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


def request_code(client: TestClient, target_type: str, target: str):
    return client.post(
        "/api/v1/auth/verification-codes",
        json={"target_type": target_type, "target": target, "purpose": "register"},
    )


def stub_code(client: TestClient, target_type: str, target: str) -> str:
    """从非生产测试通道取最近一次投递的验证码（不经 API 响应返回）。"""

    code = client.app.state.verification_channel.latest_code(target_type=target_type, target=target, purpose="register")
    assert code is not None, "测试通道未取到验证码"
    return code


def wrong_code(code: str) -> str:
    return "000000" if code != "000000" else "111111"


def register_buyer(client: TestClient, **overrides):
    email = overrides.get("email", "buyer01@example.com")
    if overrides.get("challenge_id") is None:
        code_response = request_code(client, "email", email)
        overrides["challenge_id"] = code_response.json()["data"]["challenge_id"]
    if overrides.get("verification_code") is None:
        overrides["verification_code"] = stub_code(client, "email", email)
    return client.post("/api/v1/auth/register", json=_buyer_payload(**overrides))


def register_inheritor(client: TestClient, **overrides):
    phone = overrides.get("phone", "13800138000")
    if overrides.get("challenge_id") is None:
        code_response = request_code(client, "phone", phone)
        overrides["challenge_id"] = code_response.json()["data"]["challenge_id"]
    if overrides.get("verification_code") is None:
        overrides["verification_code"] = stub_code(client, "phone", phone)
    return client.post("/api/v1/auth/register", json=_inheritor_payload(**overrides))


def refresh_token_from(response) -> str:
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{REFRESH_COOKIE_NAME}="):
            return header.split(";", 1)[0].split("=", 1)[1]
    raise AssertionError("响应未设置 Refresh Token Cookie")


def test_verification_code_phone_flow_and_reuse(env: AuthEnv) -> None:
    response = env.client.post(
        "/api/v1/auth/verification-codes",
        json={"target_type": "phone", "target": "13800138000", "purpose": "register"},
        headers={"X-Request-ID": "req-code-001"},
    )
    assert response.status_code == 202
    assert response.headers["X-Request-ID"] == "req-code-001"
    assert response.headers["X-RateLimit-Limit"]
    body = response.json()
    assert body["code"] == 0
    assert body["message"] == "success"
    assert body["request_id"] == "req-code-001"
    data = body["data"]
    assert isinstance(data["challenge_id"], int) and data["challenge_id"] > 0
    assert data["target_type"] == "phone"
    assert data["target_masked"] == "138****8000"
    assert data["expires_in"] == 300
    assert data["resend_after"] == 60
    code = env.channel.latest_code(target_type="phone", target="13800138000")
    assert code is not None and len(code) == 6 and code.isdigit()
    assert code not in response.text
    challenge = env.store.challenges[data["challenge_id"]]
    assert challenge.code_hash == sha256_hex(code)
    assert code not in challenge.code_hash

    # 同一未过期挑战优先复用剩余时间，且不产生新的挑战
    reuse = request_code(env.client, "phone", "13800138000")
    assert reuse.status_code == 202
    reuse_data = reuse.json()["data"]
    assert reuse_data["challenge_id"] == data["challenge_id"]
    assert 0 < reuse_data["expires_in"] <= 300
    assert 0 <= reuse_data["resend_after"] <= 60
    assert len(env.store.challenges) == 1

    # 邮箱目标规范化后脱敏并生成独立挑战
    email_response = request_code(env.client, "email", "User@Example.COM")
    assert email_response.status_code == 202
    email_data = email_response.json()["data"]
    assert email_data["target_masked"] == "u***@example.com"
    assert email_data["challenge_id"] != data["challenge_id"]
    assert env.store.challenges[email_data["challenge_id"]].target == "user@example.com"


def test_verification_code_stub_random_per_challenge_and_test_channel(env: AuthEnv, monkeypatch) -> None:
    calls: list[int] = []

    def fake_randbelow(bound: int) -> int:
        calls.append(bound)
        return (12345, 67890)[len(calls) - 1]

    monkeypatch.setattr("app.services.verification.secrets.randbelow", fake_randbelow)

    first = request_code(env.client, "phone", "13800138000")
    second = request_code(env.client, "phone", "13900139000")
    assert first.status_code == 202 and second.status_code == 202
    assert calls == [10**6, 10**6]

    first_id = first.json()["data"]["challenge_id"]
    second_id = second.json()["data"]["challenge_id"]
    first_code = env.channel.latest_code(target_type="phone", target="13800138000")
    second_code = env.channel.latest_code(target_type="phone", target="13900139000")
    assert first_code == "012345"
    assert second_code == "067890"
    assert first_code not in first.text and second_code not in second.text
    assert env.store.challenges[first_id].code_hash == sha256_hex("012345")
    assert env.store.challenges[second_id].code_hash == sha256_hex("067890")
    assert env.store.challenges[first_id].code_hash != env.store.challenges[second_id].code_hash


def test_verification_code_gateway_provider_unavailable(env: AuthEnv) -> None:
    settings = env.settings.model_copy(update={"verification_code_provider": "gateway"})
    gateway_service = AuthService(
        settings=settings,
        store=env.store,
        limiter=env.limiter,
        revocation=env.revocation,
        clock=env.clock,
    )
    env.app.dependency_overrides[get_auth_service] = lambda: gateway_service
    response = request_code(env.client, "phone", "13800138000")
    assert response.status_code == 503
    assert response.json()["code"] == 50301
    assert env.store.challenges == {}


def test_verification_code_rejects_registered_target(env: AuthEnv) -> None:
    assert register_buyer(env.client).status_code == 201
    duplicate = request_code(env.client, "email", "buyer01@example.com")
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == 40902
    assert duplicate.json()["errors"] == []


def test_verification_code_target_minute_limit_after_challenge_locked(env: AuthEnv) -> None:
    first = request_code(env.client, "phone", "13800138000")
    challenge_id = first.json()["data"]["challenge_id"]
    code = stub_code(env.client, "phone", "13800138000")
    for _ in range(5):
        failed = env.client.post(
            "/api/v1/auth/register",
            json=_inheritor_payload(challenge_id=challenge_id, verification_code=wrong_code(code)),
        )
        assert failed.status_code == 400
        assert failed.json()["code"] == 40004
    assert env.store.challenges[challenge_id].failed_attempts == 5
    # 挑战已失效（失败 5 次），同一目标 1 分钟内再次发送触发 42901
    blocked = request_code(env.client, "phone", "13800138000")
    assert blocked.status_code == 429
    assert blocked.json()["code"] == 42901
    assert int(blocked.headers["Retry-After"]) >= 1
    env.clock.advance(seconds=61)
    allowed = request_code(env.client, "phone", "13800138000")
    assert allowed.status_code == 202
    assert allowed.json()["data"]["challenge_id"] != challenge_id


def test_verification_code_ip_hour_limit(env: AuthEnv) -> None:
    for index in range(10):
        response = request_code(env.client, "phone", f"1380000{index:04d}")
        assert response.status_code == 202
    blocked = request_code(env.client, "phone", "13900009999")
    assert blocked.status_code == 429
    assert blocked.json()["code"] == 42901
    env.clock.advance(seconds=3601)
    assert request_code(env.client, "phone", "13900009999").status_code == 202


def test_register_inheritor_success_and_p0_verification(env: AuthEnv) -> None:
    response = register_inheritor(env.client)
    assert response.status_code == 201
    assert response.headers["X-RateLimit-Limit"]
    body = response.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["token_type"] == "Bearer"
    assert data["expires_in"] == 900
    assert data["access_token"]
    user = data["user"]
    assert user["username"] == "artist_01"
    assert user["role"] == "inheritor"
    assert user["phone"] == "138****8000"
    assert user["email"] is None
    assert user["is_active"] is True
    assert user["is_verified"] is True
    assert user["cert_status"] == "verified"
    assert "password" not in response.text
    code = env.channel.latest_code(target_type="phone", target="13800138000")
    assert code is not None and code not in response.text

    stored = env.store.users[1]
    assert stored.password_hash.startswith("$argon2id$")
    assert "Craft2026" not in stored.password_hash
    profile = env.store.inheritor_profiles[1]
    assert profile.cert_status == "verified"
    assert profile.is_certified is True
    assert profile.sub_types == ["blue_and_white", "su_xiu"]
    assert env.store.challenges[1].consumed_at is not None

    cookie_headers = response.headers.get_list("set-cookie")
    assert len(cookie_headers) == 3
    token = refresh_token_from(response)
    for header in cookie_headers:
        assert f"{REFRESH_COOKIE_NAME}={token}" in header
        assert "HttpOnly" in header
        assert "Secure" in header
        assert "samesite=strict" in header.lower()
    for path in ("/api/v1/auth/refresh", "/api/v1/auth/logout", "/api/v1/auth/logout-all"):
        assert any(f"Path={path}" in header for header in cookie_headers)
    session = env.store.sessions[1]
    assert session.refresh_token_hash == sha256_hex(token)
    assert token not in session.refresh_token_hash


def test_register_buyer_and_me_response(env: AuthEnv) -> None:
    response = register_buyer(env.client)
    assert response.status_code == 201
    data = response.json()["data"]
    assert data["user"]["role"] == "buyer"
    assert data["user"]["email"] == "b***@example.com"
    assert data["user"]["phone"] is None
    assert data["user"]["cert_status"] is None
    assert "buyer01@example.com" not in response.text
    profile = env.store.buyer_profiles[1]
    assert str(profile.budget_min) == "5000"
    assert str(profile.budget_max) == "12000"

    me = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {data['access_token']}"})
    assert me.status_code == 200
    me_data = me.json()["data"]
    assert me_data["user"]["id"] == 1
    assert me_data["user"]["username"] == "buyer_01"
    assert "password_hash" not in me.text
    assert me_data["inheritor_profile"] is None
    assert me_data["buyer_profile"] == {
        "buyer_type": "collector",
        "interested_crafts": ["ceramic"],
        "company_name": "青瓷研究所",
        "budget_range": "5000-12000",
        "bio": None,
    }


def test_inheritor_me_returns_profile(env: AuthEnv) -> None:
    response = register_inheritor(env.client)
    token = response.json()["data"]["access_token"]
    me = env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    data = me.json()["data"]
    assert data["buyer_profile"] is None
    profile = data["inheritor_profile"]
    assert profile["real_name"] == "张三"
    assert profile["craft_types"] == ["ceramic", "embroidery"]
    assert profile["cert_status"] == "verified"
    assert profile["is_certified"] is True
    assert profile["awards"] == ["省级非遗传承人"]


def test_register_duplicate_fields(env: AuthEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    env.client.cookies.clear()
    assert register_buyer(env.client).status_code == 201
    env.client.cookies.clear()

    # 不同手机号但用户名重复
    response = register_inheritor(env.client, phone="13900139000")
    assert response.status_code == 409
    assert response.json()["code"] == 40902
    assert response.json()["message"] == "该用户名已注册"

    # 已注册邮箱再次发送验证码直接冲突
    duplicate_email = request_code(env.client, "email", "buyer01@example.com")
    assert duplicate_email.status_code == 409
    assert duplicate_email.json()["code"] == 40902

    # 已注册邮箱即使持有有效验证码挑战，注册阶段仍按唯一性冲突拒绝且不消费挑战
    code = env.channel.generate_code()
    challenge = asyncio.run(
        env.store.create_challenge(
            target_type="email",
            target="buyer01@example.com",
            purpose="register",
            code_hash=sha256_hex(code),
            expires_at=env.clock.now + timedelta(seconds=300),
            created_at=env.clock.now,
        )
    )
    duplicate_email_reg = env.client.post(
        "/api/v1/auth/register",
        json=_buyer_payload(
            username="buyer_02",
            challenge_id=challenge.id,
            verification_code=code,
        ),
    )
    assert duplicate_email_reg.status_code == 409
    assert duplicate_email_reg.json()["code"] == 40902
    assert env.store.challenges[challenge.id].consumed_at is None


def test_register_code_errors_and_challenge_states(env: AuthEnv) -> None:
    code = request_code(env.client, "phone", "13800138000")
    challenge_id = code.json()["data"]["challenge_id"]
    valid_code = stub_code(env.client, "phone", "13800138000")
    wrong = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_payload(challenge_id=challenge_id, verification_code=wrong_code(valid_code)),
    )
    assert wrong.status_code == 400
    assert wrong.json()["code"] == 40004
    assert env.store.challenges[challenge_id].failed_attempts == 1
    assert env.store.challenges[challenge_id].consumed_at is None

    # 目标地址与验证码挑战不一致
    mismatch = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_payload(phone="13900139000", challenge_id=challenge_id, verification_code=valid_code),
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["code"] == 40004

    # 挑战不存在
    missing = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_payload(challenge_id=999999, verification_code=valid_code),
    )
    assert missing.status_code == 400
    assert missing.json()["code"] == 40004

    # 成功消费后同一挑战不可重复使用
    ok = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_payload(challenge_id=challenge_id, verification_code=valid_code),
    )
    assert ok.status_code == 201
    assert valid_code not in ok.text
    reused = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_payload(
            username="artist_03",
            phone="13600136000",
            challenge_id=challenge_id,
            verification_code=valid_code,
        ),
    )
    assert reused.status_code == 400
    assert reused.json()["code"] == 40004


def test_register_expired_challenge_and_locked_after_five_failures(env: AuthEnv) -> None:
    code = request_code(env.client, "phone", "13800138000")
    challenge_id = code.json()["data"]["challenge_id"]
    valid_code = stub_code(env.client, "phone", "13800138000")
    env.clock.advance(seconds=301)
    expired = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_payload(challenge_id=challenge_id, verification_code=valid_code),
    )
    assert expired.status_code == 400
    assert expired.json()["code"] == 40004

    env.client.cookies.clear()
    second = request_code(env.client, "phone", "13900139000")
    second_id = second.json()["data"]["challenge_id"]
    second_code = stub_code(env.client, "phone", "13900139000")
    for attempt in range(5):
        failed = env.client.post(
            "/api/v1/auth/register",
            json=_inheritor_payload(
                username="locked_user",
                phone="13900139000",
                challenge_id=second_id,
                verification_code=wrong_code(second_code),
            ),
        )
        assert failed.status_code == 400
        assert env.store.challenges[second_id].failed_attempts == attempt + 1
    locked = env.client.post(
        "/api/v1/auth/register",
        json=_inheritor_payload(
            username="locked_user",
            phone="13900139000",
            challenge_id=second_id,
            verification_code=second_code,
        ),
    )
    assert locked.status_code == 400
    assert locked.json()["code"] == 40004
    assert env.store.challenges[second_id].failed_attempts == 5


def test_login_identifier_variants_and_unified_failure(env: AuthEnv) -> None:
    register_inheritor(env.client)
    env.client.cookies.clear()
    register_buyer(env.client)
    env.client.cookies.clear()

    for identifier in ("artist_01", "13800138000"):
        response = env.client.post("/api/v1/auth/login", json={"identifier": identifier, "password": "Craft2026"})
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["token_type"] == "Bearer"
        assert data["user"]["username"] == "artist_01"
        assert refresh_token_from(response)
    env.clock.advance(seconds=2)
    email_login = env.client.post(
        "/api/v1/auth/login", json={"identifier": "  BUYER01@Example.com ", "password": "Craft2026"}
    )
    assert email_login.status_code == 200
    assert email_login.json()["data"]["user"]["username"] == "buyer_01"
    assert env.store.users[2].last_login_at == env.clock.now

    wrong_password = env.client.post("/api/v1/auth/login", json={"identifier": "artist_01", "password": "WrongPass1"})
    unknown_user = env.client.post("/api/v1/auth/login", json={"identifier": "no_such_user", "password": "WrongPass1"})
    assert wrong_password.status_code == 400
    assert unknown_user.status_code == 400
    assert wrong_password.json()["code"] == unknown_user.json()["code"] == 40005
    assert wrong_password.json()["message"] == unknown_user.json()["message"] == "登录标识或密码错误"
    assert wrong_password.json()["errors"] == []


def test_login_disabled_account_and_validation(env: AuthEnv) -> None:
    register_inheritor(env.client)
    env.client.cookies.clear()
    from dataclasses import replace

    env.store.users[1] = replace(env.store.users[1], is_active=False)
    disabled = env.client.post("/api/v1/auth/login", json={"identifier": "artist_01", "password": "Craft2026"})
    assert disabled.status_code == 401
    assert disabled.json()["code"] == 40103

    invalid = env.client.post("/api/v1/auth/login", json={"identifier": "artist_01", "password": "short"})
    assert invalid.status_code == 400
    assert invalid.json()["code"] == 40001
    assert invalid.json()["errors"][0]["field"] == "body.password"


def test_login_identifier_failure_quota(env: AuthEnv) -> None:
    register_inheritor(env.client)
    env.client.cookies.clear()

    async def fill_failures() -> None:
        for _ in range(10):
            await env.limiter.consume("auth:login:id:artist_01", 10, 60)

    asyncio.run(fill_failures())
    blocked = env.client.post("/api/v1/auth/login", json={"identifier": "artist_01", "password": "WrongPass1"})
    assert blocked.status_code == 429
    assert blocked.json()["code"] == 42901
    assert int(blocked.headers["Retry-After"]) >= 1


def test_login_ip_rate_limit(env: AuthEnv) -> None:
    for index in range(10):
        response = env.client.post(
            "/api/v1/auth/login", json={"identifier": f"ghost_{index}", "password": "WrongPass1"}
        )
        assert response.status_code == 400
    blocked = env.client.post("/api/v1/auth/login", json={"identifier": "ghost_10", "password": "WrongPass1"})
    assert blocked.status_code == 429
    assert blocked.json()["code"] == 42901
    env.clock.advance(seconds=61)
    allowed = env.client.post("/api/v1/auth/login", json={"identifier": "ghost_10", "password": "WrongPass1"})
    assert allowed.status_code == 400


def test_unified_validation_error_envelope_and_strict_json(env: AuthEnv) -> None:
    invalid = env.client.post(
        "/api/v1/auth/register",
        json={"role": "admin", "username": "x"},
        headers={"X-Request-ID": "req-validation-1"},
    )
    assert invalid.status_code == 400
    body = invalid.json()
    assert body["code"] == 40001
    assert body["message"] == "参数校验失败"
    assert body["request_id"] == "req-validation-1"
    assert invalid.headers["X-Request-ID"] == "req-validation-1"
    assert isinstance(body["errors"], list) and body["errors"]
    assert all({"field", "code", "message"} <= set(item) for item in body["errors"])
    assert all(not item["field"].startswith("body.body") for item in body["errors"])

    extra = env.client.post(
        "/api/v1/auth/login",
        json={"identifier": "user_01", "password": "Craft2026", "unexpected": True},
    )
    assert extra.status_code == 400
    assert extra.json()["code"] == 40001
    assert any(item["code"] == "extra_forbidden" for item in extra.json()["errors"])

    malformed = env.client.post(
        "/api/v1/auth/login",
        content=b'{"identifier": "user_01", ',
        headers={"Content-Type": "application/json"},
    )
    assert malformed.status_code == 400
    assert malformed.json()["code"] == 40002
    assert malformed.json()["errors"] == [] or isinstance(malformed.json()["errors"], list)

    duplicate_key = env.client.post(
        "/api/v1/auth/login",
        content=b'{"identifier": "a", "identifier": "b", "password": "Craft2026"}',
        headers={"Content-Type": "application/json"},
    )
    assert duplicate_key.status_code == 400
    assert duplicate_key.json()["code"] == 40002

    not_found = env.client.get("/api/v1/no-such-route")
    assert not_found.status_code == 404
    assert not_found.json()["code"] == 40401
    assert not_found.json()["errors"] == []

    wrong_method = env.client.get("/api/v1/auth/login")
    assert wrong_method.status_code == 405
    assert "errors" in wrong_method.json()
