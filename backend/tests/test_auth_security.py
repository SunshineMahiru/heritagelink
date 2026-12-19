"""认证安全原语、Cookie 与限流实现测试（P3-02）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import Response

from app.core.config import Settings
from app.core.rate_limit import InMemoryRateLimiter, merge_rate_headers
from app.core.security import (
    REFRESH_COOKIE_NAME,
    REFRESH_COOKIE_PATHS,
    AuthConfigurationError,
    InMemoryRevocationStore,
    TokenDecodeError,
    clear_refresh_cookie,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    set_refresh_cookie,
    sha256_hex,
    verify_password,
)


def _settings(**overrides) -> Settings:
    values = {
        "app_env": "test",
        "jwt_secret_key": "unit-test-secret-key-for-access-token-signing",
        "jwt_access_ttl_seconds": 900,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_password_hash_is_argon2id_and_verifies() -> None:
    hashed = hash_password("Craft2026pass")
    assert hashed.startswith("$argon2id$")
    assert "Craft2026pass" not in hashed
    assert verify_password(hashed, "Craft2026pass") is True
    assert verify_password(hashed, "Craft2026wrong") is False
    assert verify_password("not-a-hash", "Craft2026pass") is False
    assert hash_password("Craft2026pass") != hashed


def test_sha256_and_refresh_token_entropy() -> None:
    token_a, token_b = generate_refresh_token(), generate_refresh_token()
    assert token_a != token_b
    assert len(token_a) >= 64
    assert len(sha256_hex(token_a)) == 64
    assert sha256_hex(token_a) != token_a


def test_access_token_roundtrip_contains_required_claims() -> None:
    settings = _settings()
    issued = create_access_token(
        settings, user_id=7, sid="11111111-1111-1111-1111-111111111111", role="inheritor", token_version=3
    )
    claims = decode_access_token(settings, issued.token)
    assert claims.user_id == 7
    assert claims.sid == "11111111-1111-1111-1111-111111111111"
    assert claims.role == "inheritor"
    assert claims.token_version == 3
    assert claims.jti == issued.jti
    assert issued.expires_in == 900
    payload = jwt.decode(
        issued.token,
        settings.jwt_secret_key,
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    for key in ("sub", "sid", "jti", "role", "token_version", "iat", "exp", "iss", "aud"):
        assert key in payload
    assert "password" not in payload


def test_access_token_expired_returns_40101() -> None:
    settings = _settings(jwt_leeway_seconds=0)
    past = datetime.now(UTC) - timedelta(seconds=1000)
    issued = create_access_token(settings, user_id=1, sid="sid-1", role="buyer", token_version=0, now=past)
    with pytest.raises(TokenDecodeError) as exc_info:
        decode_access_token(settings, issued.token)
    assert exc_info.value.code == 40101


def test_access_token_invalid_signature_or_issuer_returns_40102() -> None:
    settings = _settings()
    issued = create_access_token(settings, user_id=1, sid="sid-1", role="buyer", token_version=0)
    tampered = issued.token[:-2] + ("aa" if not issued.token.endswith("aa") else "bb")
    with pytest.raises(TokenDecodeError) as exc_info:
        decode_access_token(settings, tampered)
    assert exc_info.value.code == 40102

    other_issuer = _settings(jwt_issuer="other-service")
    with pytest.raises(TokenDecodeError) as exc_info:
        decode_access_token(other_issuer, issued.token)
    assert exc_info.value.code == 40102

    with pytest.raises(TokenDecodeError) as exc_info:
        decode_access_token(settings, "")
    assert exc_info.value.code == 40101


def test_access_token_rejects_alg_none_and_missing_claims() -> None:
    settings = _settings()
    forged = jwt.encode({"sub": "1"}, "", algorithm="none")
    with pytest.raises(TokenDecodeError):
        decode_access_token(settings, forged)

    missing_jti = jwt.encode(
        {
            "sub": "1",
            "sid": "sid-1",
            "role": "buyer",
            "token_version": 0,
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(minutes=5)).timestamp()),
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
        },
        settings.jwt_secret_key,
        algorithm="HS256",
    )
    with pytest.raises(TokenDecodeError) as exc_info:
        decode_access_token(settings, missing_jti)
    assert exc_info.value.code == 40102


def test_missing_jwt_secret_raises_configuration_error() -> None:
    settings = _settings(jwt_secret_key=None)
    with pytest.raises(AuthConfigurationError):
        create_access_token(settings, user_id=1, sid="sid-1", role="buyer", token_version=0)


def test_refresh_cookie_paths_and_attributes() -> None:
    settings = _settings()
    response = Response()
    set_refresh_cookie(response, "refresh-token-value", settings)
    cookies = response.headers.getlist("set-cookie")
    assert len(cookies) == len(REFRESH_COOKIE_PATHS)
    joined = "\n".join(cookies)
    assert f"{REFRESH_COOKIE_NAME}=refresh-token-value" in joined
    for path in REFRESH_COOKIE_PATHS:
        assert f"Path={path}" in joined
    lowered = joined.lower()
    assert "httponly" in lowered
    assert "secure" in lowered
    assert "samesite=strict" in lowered

    clear_response = Response()
    clear_refresh_cookie(clear_response)
    clear_cookies = clear_response.headers.getlist("set-cookie")
    assert len(clear_cookies) == len(REFRESH_COOKIE_PATHS)
    assert all("Max-Age=0" in item for item in clear_cookies)


@pytest.mark.asyncio
async def test_in_memory_revocation_store_roundtrip() -> None:
    store = InMemoryRevocationStore()
    assert await store.is_revoked("jti-1") is False
    await store.revoke("jti-1", 60)
    assert await store.is_revoked("jti-1") is True
    await store.revoke("jti-2", 0)
    assert await store.is_revoked("jti-2") is False


@pytest.mark.asyncio
async def test_in_memory_rate_limiter_peek_consume_and_reset() -> None:
    now = [1000.0]
    limiter = InMemoryRateLimiter(clock=lambda: now[0])
    assert (await limiter.peek("k", 2, 60)).allowed is True
    first = await limiter.consume("k", 2, 60)
    assert (first.allowed, first.limit, first.remaining) == (True, 2, 1)
    second = await limiter.consume("k", 2, 60)
    assert (second.allowed, second.remaining) == (True, 0)
    third = await limiter.consume("k", 2, 60)
    assert third.allowed is False
    assert third.remaining == 0
    assert third.headers()["Retry-After"] == "60"
    blocked = await limiter.peek("k", 2, 60)
    assert blocked.allowed is False and blocked.reset_after == 60
    # 窗口滑动后恢复
    now[0] += 61
    assert (await limiter.peek("k", 2, 60)).allowed is True
    merged = merge_rate_headers(first, second, third)
    assert merged["X-RateLimit-Limit"] == "2"
    assert merged["X-RateLimit-Remaining"] == "0"
    assert merged["Retry-After"] == "60"
