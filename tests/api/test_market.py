"""市场与定价接口自动化用例（P4-03，AC-06）：趋势、匹配买家、定价建议与确认定价。

依据接口规范 v1.3 第 6.1/6.2/6.10/6.11 节；市场样本与买家匹配记录由内存 Store 提供。
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from api_support import ApiEnv, auth_header, default_seeds, demo_buyers, demo_matches
from fastapi.testclient import TestClient

REMOVE = object()


@pytest.fixture()
def env():
    environment = ApiEnv()
    yield environment
    environment.close()


@pytest.fixture()
def env_factory():
    created: list[ApiEnv] = []

    def make(**kwargs) -> ApiEnv:
        environment = ApiEnv(**kwargs)
        created.append(environment)
        return environment

    yield make
    for environment in created:
        environment.close()


def _pricing_body(**overrides) -> dict:
    payload = {"work_id": 1, "material_cost": "100", "hours_spent": "10"}
    for key, value in overrides.items():
        if value is REMOVE:
            payload.pop(key, None)
        else:
            payload[key] = value
    return payload


def _create_pricing(env: ApiEnv, token: str):
    return env.client.post("/api/v1/market/pricing", json=_pricing_body(), headers=auth_header(token))


def _confirm(env: ApiEnv, token: str, pricing_id: int, *, key: str | None = "confirm-1", **overrides):
    payload = {
        "price_min": "380",
        "price_max": "420",
        "note": "与买家协商后确认",
        "expected_work_status": "analyzed",
    }
    payload.update(overrides)
    headers = auth_header(token)
    if key is not None:
        headers["Idempotency-Key"] = key
    return env.client.post(f"/api/v1/market/pricing/{pricing_id}/confirm", json=payload, headers=headers)


# ---------------------------------------------------------------------------
# 市场趋势
# ---------------------------------------------------------------------------
def test_market_trends_ok(env: ApiEnv) -> None:
    _, token = env.register_buyer(1)
    response = env.client.get(
        "/api/v1/market/trends",
        params={"craft_type": "ceramic", "time_range": "6m"},
        headers=auth_header(token),
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sample_count"] == 6
    assert data["data_deadline"] == "2026-12-14"
    assert data["disclaimer"] == "基于人工整理样本，非实时行情"
    assert data["demand_level"] == "low"
    assert data["price_range"] == {
        "min": "100.00",
        "max": "600.00",
        "median": "350.00",
        "q1": "225.00",
        "q3": "475.00",
    }
    assert data["hot_styles"][0] == {"code": "traditional_pattern", "sample_count": 4}
    assert len(data["sources"]) == 6
    assert data["sources"][0] == {"source_url": "https://example.com/1", "collected_at": "2026-12-10"}
    assert "数据截止 2026-12-14" in data["trend_summary"]


def test_market_trends_requires_auth(env: ApiEnv) -> None:
    response = env.client.get("/api/v1/market/trends", params={"craft_type": "ceramic"})
    assert response.status_code == 401
    assert response.json()["code"] == 40101


TREND_INVALID_QUERIES = [
    ({}, "query.craft_type", "missing"),
    ({"craft_type": "jade"}, None, None),
    ({"craft_type": "ceramic", "sub_type": "su_xiu"}, None, None),
    ({"craft_type": "ceramic", "style": "realistic_delicate"}, None, None),
    ({"craft_type": "ceramic", "time_range": "7d"}, None, None),
]


@pytest.mark.parametrize(("params", "field", "error_code"), TREND_INVALID_QUERIES)
def test_market_trends_parameter_errors(env: ApiEnv, params: dict, field: str | None, error_code: str | None) -> None:
    _, token = env.register_buyer(1)
    response = env.client.get("/api/v1/market/trends", params=params, headers=auth_header(token))
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == 40001
    if field is not None:
        assert any(item["field"] == field and item["code"] == error_code for item in body["errors"])


def test_market_trends_small_sample_limitation(env_factory) -> None:
    env = env_factory(seeds=default_seeds()[:3])
    _, token = env.register_buyer(1)
    response = env.client.get("/api/v1/market/trends", params={"craft_type": "ceramic"}, headers=auth_header(token))
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sample_count"] == 3
    assert data["demand_level"] is None
    assert "低于最小样本量" in data["trend_summary"]


def test_market_trends_empty_sample_no_conclusion(env_factory) -> None:
    env = env_factory(seeds=[])
    _, token = env.register_buyer(1)
    response = env.client.get("/api/v1/market/trends", params={"craft_type": "ceramic"}, headers=auth_header(token))
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["sample_count"] == 0 and data["demand_level"] is None
    assert data["price_range"] == {"min": None, "max": None, "median": None, "q1": None, "q3": None}
    assert "暂无可用静态样本" in data["trend_summary"]


# ---------------------------------------------------------------------------
# 匹配买家
# ---------------------------------------------------------------------------
def test_market_matches_ok_and_filters(env_factory) -> None:
    # 分页/筛选语义专用：显式 opt-in 预置带 viewed 状态的历史匹配记录，不依赖服务自动生成。
    env = env_factory(matches=demo_matches())
    _, token = env.register_inheritor(1)
    response = env.client.get("/api/v1/market/matches/1", headers=auth_header(token))
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["total"] == 2 and data["total_pages"] == 1
    assert [item["match_id"] for item in data["items"]] == [2, 1]
    first = data["items"][0]
    assert first["buyer"]["display_name"] == "收藏家甲"
    assert "contact" not in first["buyer"]
    assert first["data_deadline"] == "2026-12-14"
    viewed = env.client.get("/api/v1/market/matches/1", params={"status": "viewed"}, headers=auth_header(token))
    assert [item["match_id"] for item in viewed.json()["data"]["items"]] == [1]
    paged = env.client.get("/api/v1/market/matches/1", params={"page": 1, "page_size": 1}, headers=auth_header(token))
    assert len(paged.json()["data"]["items"]) == 1 and paged.json()["data"]["total_pages"] == 2
    high = env.client.get("/api/v1/market/matches/1", params={"min_score": "0.95"}, headers=auth_header(token))
    assert high.json()["data"]["total"] == 0


def test_market_matches_generated_for_enabled_buyers_without_preinsert(env_factory) -> None:
    """回归 A-BE-01 / B-QA-02：不预插 match 行，由真实服务依据启用买家档案生成并幂等落库。"""

    env = env_factory(buyers=demo_buyers())
    env.market_store.work = replace(
        env.market_store.work, price_min=Decimal("500"), price_max=Decimal("600")
    )
    _, token = env.register_inheritor(1)
    assert env.market_store.matches == []

    first = env.client.get("/api/v1/market/matches/1", headers=auth_header(token))
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["total"] == 3 and len(data["items"]) == 3
    scores = {item["buyer"]["buyer_id"]: item["match_score"] for item in data["items"]}
    # 真实权重：工艺 0.7 + 预算交集 0.2 + 买家类型亲和度 0.1（collector=1.0 / brand=0.8 / platform=0.8）
    assert scores == pytest.approx({10: 1.0, 11: 0.78, 12: 0.28}, abs=1e-4)
    for item in data["items"]:
        assert item["match_id"] > 0
        assert 0 < item["match_score"] <= 1
        assert item["buyer"]["buyer_id"] in {10, 11, 12}
        assert item["match_reason"]
    assert [item["match_score"] for item in data["items"]] == sorted(
        (item["match_score"] for item in data["items"]), reverse=True
    )

    # 再次查询幂等：不重复插行、match_id 与分数保持稳定
    second = env.client.get("/api/v1/market/matches/1", headers=auth_header(token))
    assert second.status_code == 200
    replay = second.json()["data"]
    assert replay["total"] == 3
    assert [(item["match_id"], item["buyer"]["buyer_id"]) for item in replay["items"]] == [
        (item["match_id"], item["buyer"]["buyer_id"]) for item in data["items"]
    ]
    assert len(env.market_store.matches) == 3


def test_market_matches_returns_empty_without_enabled_buyers(env: ApiEnv) -> None:
    """无启用买家时返回真实空态，而不是靠测试夹具预插假记录。"""

    _, token = env.register_inheritor(1)
    assert env.market_store.matches == []
    response = env.client.get("/api/v1/market/matches/1", headers=auth_header(token))
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["total"] == 0 and data["items"] == [] and data["total_pages"] == 0
    assert env.market_store.matches == []


def test_market_matches_requires_auth(env: ApiEnv) -> None:
    response = env.client.get("/api/v1/market/matches/1")
    assert response.status_code == 401
    assert response.json()["code"] == 40101


def test_market_matches_forbidden_for_non_owner(env: ApiEnv) -> None:
    _, owner_token = env.register_inheritor(1)
    _, other_token = env.register_inheritor(2)
    assert env.client.get("/api/v1/market/matches/1", headers=auth_header(owner_token)).status_code == 200
    response = env.client.get("/api/v1/market/matches/1", headers=auth_header(other_token))
    assert response.status_code == 403
    assert response.json()["code"] == 40303


def test_market_matches_not_found_and_parameter_errors(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    missing = env.client.get("/api/v1/market/matches/999", headers=auth_header(token))
    assert missing.status_code == 404
    assert missing.json()["code"] == 40401
    bad_status = env.client.get("/api/v1/market/matches/1", params={"status": "unknown"}, headers=auth_header(token))
    assert bad_status.status_code == 400
    assert bad_status.json()["code"] == 40001
    bad_score = env.client.get("/api/v1/market/matches/1", params={"min_score": "1.5"}, headers=auth_header(token))
    assert bad_score.status_code == 400
    assert any(item["field"] == "query.min_score" for item in bad_score.json()["errors"])
    bad_page = env.client.get("/api/v1/market/matches/1", params={"page_size": 101}, headers=auth_header(token))
    assert bad_page.status_code == 400
    assert any(item["field"] == "query.page_size" for item in bad_page.json()["errors"])


# ---------------------------------------------------------------------------
# 定价建议与确认定价
# ---------------------------------------------------------------------------
def test_market_pricing_ok(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    response = _create_pricing(env, token)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["pricing_id"] == 1 and data["work_id"] == 1
    assert data["currency"] == "CNY" and data["amount_unit"] == "yuan"
    assert data["material_cost"] == "100.00" and data["hours_spent"] == 10.0
    assert data["hourly_rate"] == "50.00"
    assert data["disclaimer"] == "基于人工整理样本，非实时行情"
    assert data["data_deadline"] == "2026-12-14"
    assert isinstance(data["factors"], list) and len(data["factors"]) == 3
    assert isinstance(data["limitations"], list) and data["limitations"]
    suggested = float(data["suggested_price"])
    assert float(data["suggested_min"]) <= suggested <= float(data["suggested_max"])
    assert "建议价" in data["pricing_logic"]


def test_market_pricing_requires_auth_and_inheritor(env: ApiEnv) -> None:
    unauth = env.client.post("/api/v1/market/pricing", json=_pricing_body())
    assert unauth.status_code == 401
    assert unauth.json()["code"] == 40101
    _, buyer_token = env.register_buyer(1)
    forbidden = env.client.post("/api/v1/market/pricing", json=_pricing_body(), headers=auth_header(buyer_token))
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == 40301


def test_market_pricing_non_owner_forbidden(env: ApiEnv) -> None:
    env.register_inheritor(1)
    _, other_token = env.register_inheritor(2)
    response = _create_pricing(env, other_token)
    assert response.status_code == 403
    assert response.json()["code"] == 40303


def test_market_pricing_work_without_analysis_conflict(env_factory) -> None:
    env = env_factory(has_analysis=False)
    _, token = env.register_inheritor(1)
    response = _create_pricing(env, token)
    assert response.status_code == 409
    assert response.json()["code"] == 40903


PRICING_INVALID_CASES = [
    ({"material_cost": REMOVE}, "body.material_cost", "missing"),
    ({"material_cost": "-1"}, "body.material_cost", "value_error"),
    ({"material_cost": "1.234"}, "body.material_cost", "value_error"),
    ({"hours_spent": "-1"}, "body.hours_spent", "value_error"),
    ({"hourly_rate": "-5"}, "body.hourly_rate", "value_error"),
    ({"work_id": 0}, "body.work_id", "greater_than_equal"),
    ({"complexity_score": 101}, "body.complexity_score", "less_than_equal"),
    ({"extra": 1}, "body.extra", "extra_forbidden"),
]


@pytest.mark.parametrize(("overrides", "field", "error_code"), PRICING_INVALID_CASES)
def test_market_pricing_parameter_errors(env: ApiEnv, overrides: dict, field: str, error_code: str) -> None:
    _, token = env.register_inheritor(1)
    response = env.client.post("/api/v1/market/pricing", json=_pricing_body(**overrides), headers=auth_header(token))
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == 40001
    assert any(item["field"] == field and item["code"] == error_code for item in body["errors"]), body["errors"]


def test_market_confirm_pricing_ok_and_idempotency(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    pricing_id = _create_pricing(env, token).json()["data"]["pricing_id"]
    first = _confirm(env, token, pricing_id)
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["pricing_confirmation_id"] == 1 and data["pricing_id"] == pricing_id
    assert data["price_min"] == "380.00" and data["price_max"] == "420.00"
    assert data["currency"] == "CNY" and data["confirmed_by"] == 1
    assert data["work"]["status"] == "matched"
    assert data["work"]["price_min"] == "380.00" and data["work"]["price_max"] == "420.00"

    replay = _confirm(env, token, pricing_id)
    assert replay.status_code == 200
    assert replay.json()["data"]["pricing_confirmation_id"] == 1
    conflict = _confirm(env, token, pricing_id, price_min="390")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == 40901
    stale = _confirm(env, token, pricing_id, key="confirm-2")
    assert stale.status_code == 409
    assert stale.json()["code"] == 40903


def test_market_confirm_requires_idempotency_key(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    pricing_id = _create_pricing(env, token).json()["data"]["pricing_id"]
    response = _confirm(env, token, pricing_id, key=None)
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert response.json()["errors"] == []


def test_market_confirm_invalid_idempotency_key(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    pricing_id = _create_pricing(env, token).json()["data"]["pricing_id"]
    response = _confirm(env, token, pricing_id, key="bad key")
    assert response.status_code == 400
    assert response.json()["code"] == 40001


def test_market_confirm_parameter_errors(env: ApiEnv) -> None:
    _, token = env.register_inheritor(1)
    pricing_id = _create_pricing(env, token).json()["data"]["pricing_id"]
    reversed_range = _confirm(env, token, pricing_id, price_min="500", price_max="400")
    assert reversed_range.status_code == 400
    assert reversed_range.json()["code"] == 40001
    assert any(item["field"] == "body" for item in reversed_range.json()["errors"])
    wrong_status = _confirm(env, token, pricing_id, expected_work_status="draft")
    assert wrong_status.status_code == 400
    assert wrong_status.json()["code"] == 40001
    assert any(item["field"] == "body.expected_work_status" for item in wrong_status.json()["errors"])
    long_note = _confirm(env, token, pricing_id, note="说" * 1001)
    assert long_note.status_code == 400
    assert long_note.json()["code"] == 40001
    assert any(item["field"] == "body.note" for item in long_note.json()["errors"])


def test_market_confirm_requires_auth_and_permission(env: ApiEnv) -> None:
    _, owner_token = env.register_inheritor(1)
    pricing_id = _create_pricing(env, owner_token).json()["data"]["pricing_id"]
    unauth = env.client.post(
        f"/api/v1/market/pricing/{pricing_id}/confirm",
        json={"price_min": "380", "price_max": "420", "expected_work_status": "analyzed"},
        headers={"Idempotency-Key": "confirm-unauth"},
    )
    assert unauth.status_code == 401
    assert unauth.json()["code"] == 40101
    _, other_token = env.register_inheritor(2)
    forbidden = _confirm(env, other_token, pricing_id, key="confirm-other")
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == 40303
    missing = _confirm(env, owner_token, 999, key="confirm-missing")
    assert missing.status_code == 404
    assert missing.json()["code"] == 40401


def test_market_requires_database_available(client: TestClient) -> None:
    response = client.get("/api/v1/market/trends", params={"craft_type": "ceramic"})
    assert response.status_code == 503
    assert response.json()["code"] == 50301
    assert response.json()["errors"] == []
