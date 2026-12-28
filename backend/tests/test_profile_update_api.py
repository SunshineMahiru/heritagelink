from __future__ import annotations

import pytest

from tests.test_auth_api import AuthEnv, register_buyer, register_inheritor


@pytest.fixture()
def env():
    environment = AuthEnv()
    yield environment
    environment.close()


def _login_token(env: AuthEnv, identifier: str) -> str:
    response = env.client.post(
        "/api/v1/auth/login",
        json={"identifier": identifier, "password": "Craft2026"},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_inheritor_updates_editable_fields_and_returns_me_shape(env: AuthEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    token = _login_token(env, "artist_01")

    response = env.client.patch(
        "/api/v1/auth/me",
        json={"real_name": "  李师傅  ", "studio_name": "青花新工坊", "bio": "专注粉彩与青花分水"},
        headers=_auth(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert set(data) == {"user", "inheritor_profile", "buyer_profile"}
    assert data["inheritor_profile"]["real_name"] == "李师傅"
    assert data["inheritor_profile"]["studio_name"] == "青花新工坊"
    assert data["inheritor_profile"]["bio"] == "专注粉彩与青花分水"
    # 未修改字段保持原值
    assert data["inheritor_profile"]["region"] == "江西景德镇"
    assert data["user"]["username"] == "artist_01"

    me = env.client.get("/api/v1/auth/me", headers=_auth(token)).json()["data"]
    assert me == data


def test_inheritor_null_clears_nullable_fields(env: AuthEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    token = _login_token(env, "artist_01")

    response = env.client.patch(
        "/api/v1/auth/me",
        json={"studio_name": None, "bio": None},
        headers=_auth(token),
    )
    assert response.status_code == 200, response.text
    profile = response.json()["data"]["inheritor_profile"]
    assert profile["studio_name"] is None
    assert profile["bio"] is None


def test_buyer_updates_company_and_bio(env: AuthEnv) -> None:
    assert register_buyer(env.client).status_code == 201
    token = _login_token(env, "buyer_01")

    response = env.client.patch(
        "/api/v1/auth/me",
        json={"company_name": "云上藏瓷", "bio": "长期收藏明清青花"},
        headers=_auth(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["buyer_profile"]["company_name"] == "云上藏瓷"
    assert data["buyer_profile"]["bio"] == "长期收藏明清青花"
    assert data["inheritor_profile"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"real_name": "买家冒名"},
        {"studio_name": "买家工作室"},
        {"company_name": "买家公司", "real_name": "张三"},
    ],
)
def test_buyer_cannot_write_inheritor_fields(env: AuthEnv, payload: dict) -> None:
    assert register_buyer(env.client).status_code == 201
    token = _login_token(env, "buyer_01")

    response = env.client.patch("/api/v1/auth/me", json=payload, headers=_auth(token))
    assert response.status_code == 400
    assert response.json()["code"] == 40001


def test_inheritor_cannot_write_company_name(env: AuthEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    token = _login_token(env, "artist_01")

    response = env.client.patch(
        "/api/v1/auth/me",
        json={"company_name": "不应该允许"},
        headers=_auth(token),
    )
    assert response.status_code == 400
    assert response.json()["code"] == 40001


def test_empty_payload_and_blank_real_name_rejected(env: AuthEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    token = _login_token(env, "artist_01")

    empty = env.client.patch("/api/v1/auth/me", json={}, headers=_auth(token))
    assert empty.status_code == 400
    assert empty.json()["code"] == 40001

    blank = env.client.patch("/api/v1/auth/me", json={"real_name": "   "}, headers=_auth(token))
    assert blank.status_code in {400, 422}


def test_forbidden_account_fields_rejected_and_username_unchanged(env: AuthEnv) -> None:
    assert register_inheritor(env.client).status_code == 201
    token = _login_token(env, "artist_01")

    for payload in ({"username": "new_name"}, {"email": "hack@example.com"}, {"password": "NewPass123!"}):
        response = env.client.patch("/api/v1/auth/me", json=payload, headers=_auth(token))
        assert response.status_code in {400, 422}

    me = env.client.get("/api/v1/auth/me", headers=_auth(token)).json()["data"]
    assert me["user"]["username"] == "artist_01"


def test_unauthenticated_patch_me_rejected(env: AuthEnv) -> None:
    response = env.client.patch("/api/v1/auth/me", json={"bio": "匿名"})
    assert response.status_code == 401
