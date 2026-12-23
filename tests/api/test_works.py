"""作品接口自动化用例（P4-03，AC-02/AC-03）：正常、参数异常、权限异常与幂等键。

依据接口规范 v1.3 第 1.8/3.2~3.9 节；作品状态与图片归属由内存 Store 模拟，不连接数据库。
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from api_support import ApiEnv, auth_header
from fastapi.testclient import TestClient

REMOVE = object()


@pytest.fixture()
def env():
    environment = ApiEnv()
    yield environment
    environment.close()


def _payload(**overrides) -> dict:
    payload = {
        "title": "青花缠枝莲纹梅瓶",
        "description": "清雍正风格青花缠枝莲纹梅瓶，手工拉坯。",
        "craft_type": "ceramic",
        "sub_type": "blue_and_white",
        "style_tags": ["traditional_pattern"],
        "image_ids": [1, 2],
    }
    for key, value in overrides.items():
        if value is REMOVE:
            payload.pop(key, None)
        else:
            payload[key] = value
    return payload


def _create(env: ApiEnv, token: str, *, key: str | None = "work-create-1", **overrides):
    headers = auth_header(token)
    if key is not None:
        headers["Idempotency-Key"] = key
    return env.client.post("/api/v1/works", json=_payload(**overrides), headers=headers)


# ---------------------------------------------------------------------------
# 创建作品（正常 / 幂等 / 参数异常 / 权限异常）
# ---------------------------------------------------------------------------
def test_works_create_ok(env: ApiEnv) -> None:
    user_id, token = env.register_inheritor(1)
    assert user_id == 1
    response = _create(env, token)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["id"] == 1 and data["version"] == 1 and data["status"] == "draft"
    assert data["title"] == "青花缠枝莲纹梅瓶"
    assert data["inheritor"]["id"] == 100 and data["inheritor"]["is_certified"] is True
    assert [item["image_id"] for item in data["images"]] == [1, 2]
    assert data["images"][0]["is_primary"] is True and data["images"][1]["is_primary"] is False
    assert data["primary_image"]["image_id"] == 1


def test_works_create_replay_returns_first_result(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    first = _create(env, token, key="work-create-replay")
    replay = _create(env, token, key="work-create-replay")
    assert first.status_code == replay.status_code == 201
    assert replay.json()["data"]["id"] == first.json()["data"]["id"] == 1
    assert len(env.works_store.works) == 1


def test_works_create_same_key_different_payload_conflict(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    assert _create(env, token, key="work-create-conflict").status_code == 201
    conflict = _create(env, token, key="work-create-conflict", title="另一件作品")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == 40901
    assert conflict.json()["errors"] == []
    assert len(env.works_store.works) == 1


def test_works_create_missing_idempotency_key(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    response = _create(env, token, key=None)
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert response.json()["errors"] == []


def test_works_create_invalid_idempotency_key_pattern(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    response = _create(env, token, key="bad key")
    assert response.status_code == 400
    assert response.json()["code"] == 40001


def test_works_create_requires_auth(env: ApiEnv) -> None:
    response = env.client.post("/api/v1/works", json=_payload(), headers={"Idempotency-Key": "k-1"})
    assert response.status_code == 401
    assert response.json()["code"] == 40101


def test_works_create_forbidden_for_buyer(env: ApiEnv) -> None:
    env.register_inheritor(1)
    _, buyer_token = env.register_buyer(1)
    response = _create(env, buyer_token, image_ids=[3])
    assert response.status_code == 403
    assert response.json()["code"] == 40301


CREATE_INVALID_CASES = [
    ({"title": REMOVE}, "body.title", "missing"),
    ({"title": "   "}, "body.title", "value_error"),
    ({"craft_type": "jade"}, "body.craft_type", "literal_error"),
    ({"sub_type": "su_xiu"}, "body", "value_error"),
    ({"style_tags": ["realistic_delicate"]}, "body", "value_error"),
    ({"image_ids": []}, "body.image_ids", "value_error"),
    ({"image_ids": list(range(1, 11))}, "body.image_ids", "value_error"),
    ({"image_ids": [1, 1]}, "body.image_ids", "value_error"),
    ({"owner_id": 2}, "body.owner_id", "extra_forbidden"),
]


@pytest.mark.parametrize(("overrides", "field", "error_code"), CREATE_INVALID_CASES)
def test_works_create_parameter_errors(env: ApiEnv, overrides: dict, field: str, error_code: str) -> None:
    _, token = env.register_inheritor(1)
    response = _create(env, token, **overrides)
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == 40001
    assert any(item["field"] == field and item["code"] == error_code for item in body["errors"]), body["errors"]


def test_works_create_rejects_foreign_image(env: ApiEnv) -> None:
    env.register_inheritor(1)
    env.register_buyer(1)
    _, other_token = env.register_inheritor(2)
    response = _create(env, other_token, image_ids=[1])
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == 40001
    assert {"field": "body.image_ids[0]", "code": "image_not_owned"}.items() <= body["errors"][0].items()


def test_works_create_rejects_cross_purpose_image(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    response = _create(env, token, image_ids=[4])
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert response.json()["errors"][0]["code"] == "image_purpose_mismatch"
    assert response.json()["errors"][0]["field"] == "body.image_ids[0]"


def test_works_create_rejects_bound_and_expired_images(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    bound = _create(env, token, key="k-bound", image_ids=[9])
    assert bound.status_code == 400
    assert bound.json()["code"] == 40001
    assert bound.json()["errors"][0]["code"] == "image_already_bound"
    expired = _create(env, token, key="k-expired", image_ids=[10])
    assert expired.status_code == 400
    assert expired.json()["code"] == 40001
    assert expired.json()["errors"][0]["code"] == "image_expired"


# ---------------------------------------------------------------------------
# 列表、详情与可见性
# ---------------------------------------------------------------------------
def test_works_list_mine_and_public_visibility(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    assert _create(env, token).status_code == 201
    mine = env.client.get("/api/v1/works/mine", headers=auth_header(token))
    assert mine.status_code == 200
    data = mine.json()["data"]
    assert data["total"] == 1 and data["page"] == 1 and data["total_pages"] == 1
    assert data["items"][0]["status"] == "draft"
    public = env.client.get("/api/v1/works", params={"craft_type": "ceramic"})
    assert public.status_code == 200
    assert public.json()["data"] == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 20,
        "total_pages": 0,
    }


def test_works_public_list_shows_published_work(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    assert _create(env, token).status_code == 201
    env.works_store.works[1] = replace(env.works_store.works[1], status="published", review_status="not_required")
    response = env.client.get("/api/v1/works", params={"keyword": "青花"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["total"] == 1
    item = data["items"][0]
    assert item["id"] == 1 and item["primary_image"]["image_id"] == 1
    assert item["inheritor"]["display_name"] == "张三"


def test_works_list_mine_forbidden_for_buyer(env: ApiEnv) -> None:
    env.register_inheritor(1)
    _, buyer_token = env.register_buyer(1)
    response = env.client.get("/api/v1/works/mine", headers=auth_header(buyer_token))
    assert response.status_code == 403
    assert response.json()["code"] == 40301


def test_works_list_requires_auth_for_mine(env: ApiEnv) -> None:
    response = env.client.get("/api/v1/works/mine")
    assert response.status_code == 401
    assert response.json()["code"] == 40101


def test_works_list_parameter_errors(env: ApiEnv) -> None:
    page_zero = env.client.get("/api/v1/works", params={"page": 0})
    assert page_zero.status_code == 400
    assert any(item["field"] == "query.page" for item in page_zero.json()["errors"])
    too_many = env.client.get("/api/v1/works", params={"page_size": 101})
    assert too_many.status_code == 400
    assert any(item["field"] == "query.page_size" for item in too_many.json()["errors"])
    bad_sort = env.client.get("/api/v1/works", params={"sort": "unknown"})
    assert bad_sort.status_code == 400
    assert bad_sort.json()["code"] == 40001


def test_works_get_detail_owner_only(env: ApiEnv) -> None:
    _, owner_token = env.register_inheritor(1)
    _, buyer_token = env.register_buyer(1)
    _, other_token = env.register_inheritor(2)
    created = _create(env, owner_token)
    assert created.status_code == 201
    work_id = created.json()["data"]["id"]
    detail = env.client.get(f"/api/v1/works/{work_id}", headers=auth_header(owner_token))
    assert detail.status_code == 200
    data = detail.json()["data"]
    assert data["description"].startswith("清雍正风格")
    assert data["version"] == 1 and data["analysis_summary"] is None
    anonymous = env.client.get(f"/api/v1/works/{work_id}")
    assert anonymous.status_code == 404
    assert anonymous.json()["code"] == 40401
    buyer = env.client.get(f"/api/v1/works/{work_id}", headers=auth_header(buyer_token))
    assert buyer.status_code == 404
    assert buyer.json()["code"] == 40401
    other = env.client.get(f"/api/v1/works/{work_id}", headers=auth_header(other_token))
    assert other.status_code == 404
    assert other.json()["code"] == 40401


# ---------------------------------------------------------------------------
# 更新、删除、下架
# ---------------------------------------------------------------------------
def test_works_update_ok_and_stale_version_conflict(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    assert _create(env, token).status_code == 201
    updated = env.client.put(
        "/api/v1/works/1",
        json={"title": "新标题", "version": 1},
        headers=auth_header(token),
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["title"] == "新标题"
    assert updated.json()["data"]["version"] == 2
    stale = env.client.put(
        "/api/v1/works/1",
        json={"title": "旧版本提交", "version": 1},
        headers=auth_header(token),
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == 40903


def test_works_update_other_owner_forbidden(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    env.register_buyer(1)
    _, other_token = env.register_inheritor(2)
    assert _create(env, token).status_code == 201
    response = env.client.put(
        "/api/v1/works/1",
        json={"title": "越权修改", "version": 1},
        headers=auth_header(other_token),
    )
    assert response.status_code == 403
    assert response.json()["code"] == 40303


def test_works_update_requires_auth_and_validation(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    assert _create(env, token).status_code == 201
    unauth = env.client.put("/api/v1/works/1", json={"title": "x", "version": 1})
    assert unauth.status_code == 401
    assert unauth.json()["code"] == 40101
    no_field = env.client.put("/api/v1/works/1", json={"version": 1}, headers=auth_header(token))
    assert no_field.status_code == 400
    assert no_field.json()["code"] == 40001
    no_version = env.client.put("/api/v1/works/1", json={"title": "x"}, headers=auth_header(token))
    assert no_version.status_code == 400
    assert any(item["field"] == "body.version" for item in no_version.json()["errors"])


def test_works_delete_draft_then_not_found(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    assert _create(env, token).status_code == 201
    deleted = env.client.delete("/api/v1/works/1", headers=auth_header(token))
    assert deleted.status_code == 204 and deleted.content == b""
    after = env.client.get("/api/v1/works/1", headers=auth_header(token))
    assert after.status_code == 404
    assert after.json()["code"] == 40401


def test_works_delete_other_owner_forbidden(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    env.register_buyer(1)
    _, other_token = env.register_inheritor(2)
    assert _create(env, token).status_code == 201
    response = env.client.delete("/api/v1/works/1", headers=auth_header(other_token))
    assert response.status_code == 403
    assert response.json()["code"] == 40303


def test_works_delete_published_conflict(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    assert _create(env, token).status_code == 201
    env.works_store.works[1] = replace(env.works_store.works[1], status="published")
    response = env.client.delete("/api/v1/works/1", headers=auth_header(token))
    assert response.status_code == 409
    assert response.json()["code"] == 40903


def test_works_unpublish_ok_and_status_mismatch(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    assert _create(env, token).status_code == 201
    draft_unpublish = env.client.post(
        "/api/v1/works/1/unpublish",
        json={"reason": "主动下架", "expected_status": "published"},
        headers=auth_header(token),
    )
    assert draft_unpublish.status_code == 409
    assert draft_unpublish.json()["code"] == 40903
    env.works_store.works[1] = replace(env.works_store.works[1], status="published")
    archived = env.client.post(
        "/api/v1/works/1/unpublish",
        json={"reason": "主动下架", "expected_status": "published"},
        headers=auth_header(token),
    )
    assert archived.status_code == 200
    data = archived.json()["data"]
    assert data["status"] == "archived" and data["archived_at"] is not None


def test_works_unpublish_other_owner_forbidden(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    env.register_buyer(1)
    _, other_token = env.register_inheritor(2)
    assert _create(env, token).status_code == 201
    env.works_store.works[1] = replace(env.works_store.works[1], status="published")
    response = env.client.post(
        "/api/v1/works/1/unpublish",
        json={"reason": "越权下架", "expected_status": "published"},
        headers=auth_header(other_token),
    )
    assert response.status_code == 403
    assert response.json()["code"] == 40303


def test_works_requires_database_available(client: TestClient) -> None:
    response = client.get("/api/v1/works")
    assert response.status_code == 503
    assert response.json()["code"] == 50301
    assert response.json()["errors"] == []
