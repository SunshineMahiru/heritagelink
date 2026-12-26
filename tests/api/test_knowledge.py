"""知识库接口自动化用例（P4-03，AC-05）：检索降级、参数校验、文档详情与权限。

依据接口规范 v1.3 第 5.1/5.2 节；内存 Store 固定提供 4 篇文档，默认走关键词降级路径。
"""

from __future__ import annotations

import pytest
from api_support import ApiEnv, auth_header
from fastapi.testclient import TestClient

ITEM_KEYS = {
    "doc_id",
    "chunk_id",
    "parent_doc_id",
    "title",
    "snippet",
    "source",
    "source_url",
    "similarity",
    "chunk_index",
}


@pytest.fixture()
def env():
    environment = ApiEnv()
    yield environment
    environment.close()


def _search(env: ApiEnv, token: str, **params):
    return env.client.get("/api/v1/knowledge/search", params=params, headers=auth_header(token))


# ---------------------------------------------------------------------------
# 检索
# ---------------------------------------------------------------------------
def test_knowledge_search_keyword_fallback_ok(env: ApiEnv) -> None:
    _, token = env.register_buyer(1)
    response = _search(env, token, query="青花瓷 分水", craft_type="ceramic", top_k=2)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["query"] == "青花瓷 分水"
    assert data["degraded"] is True
    assert data["total"] == len(data["items"]) == 2
    scores = [item["similarity"] for item in data["items"]]
    assert scores == sorted(scores, reverse=True)
    top = data["items"][0]
    assert set(top) == ITEM_KEYS
    assert top["doc_id"] == 1
    assert top["source"] == "中国非物质文化遗产网"
    assert top["source_url"] == "https://example.com/doc/1"
    assert len(top["snippet"]) <= 500 and top["snippet"]


def test_knowledge_search_filter_sub_type(env: ApiEnv) -> None:
    _, token = env.register_buyer(1)
    response = _search(env, token, query="青花瓷", craft_type="ceramic", sub_type="famille_rose")
    assert response.status_code == 200
    data = response.json()["data"]
    assert [item["doc_id"] for item in data["items"]] == [2]


def test_knowledge_search_no_match_returns_empty(env: ApiEnv) -> None:
    _, token = env.register_buyer(1)
    response = _search(env, token, query="完全不相关xyz", craft_type="ceramic")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["items"] == [] and data["total"] == 0 and data["degraded"] is True


def test_knowledge_search_requires_auth(env: ApiEnv) -> None:
    response = env.client.get("/api/v1/knowledge/search", params={"query": "青花瓷"})
    assert response.status_code == 401
    assert response.json()["code"] == 40101


SEARCH_INVALID_CASES = [
    ({}, "query.query", "missing"),
    ({"query": "   "}, None, None),
    ({"query": "青花瓷", "top_k": 11}, "query.top_k", "less_than_equal"),
    ({"query": "青花瓷", "top_k": 0}, "query.top_k", "greater_than_equal"),
    ({"query": "青花瓷", "craft_type": "jade"}, None, None),
    ({"query": "青花瓷", "craft_type": "ceramic", "sub_type": "su_xiu"}, None, None),
    ({"query": "非遗", "craft_type": "general", "sub_type": "blue_and_white"}, None, None),
    ({"query": "青花瓷", "doc_type": "unknown"}, None, None),
    ({"query": "青花瓷", "sub_type": "blue_and_white"}, None, None),
]


@pytest.mark.parametrize(("params", "field", "error_code"), SEARCH_INVALID_CASES)
def test_knowledge_search_parameter_errors(
    env: ApiEnv, params: dict, field: str | None, error_code: str | None
) -> None:
    _, token = env.register_buyer(1)
    response = _search(env, token, **params)
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == 40001
    if field is not None:
        assert any(item["field"] == field and item["code"] == error_code for item in body["errors"]), body["errors"]


def test_knowledge_search_valid_filters_ok(env: ApiEnv) -> None:
    _, token = env.register_buyer(1)
    response = _search(
        env, token, query="青花瓷", craft_type="ceramic", sub_type="blue_and_white", doc_type="technique"
    )
    assert response.status_code == 200
    assert response.json()["data"]["items"][0]["doc_id"] == 1


# ---------------------------------------------------------------------------
# 文档详情
# ---------------------------------------------------------------------------
def test_knowledge_doc_detail_ok(env: ApiEnv) -> None:
    _, token = env.register_buyer(1)
    response = env.client.get("/api/v1/knowledge/docs/1", headers=auth_header(token))
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["doc_id"] == 1 and data["parent_doc_id"] == 1
    assert data["title"] == "青花瓷分水技法"
    assert data["craft_type"] == "ceramic" and data["sub_type"] == "blue_and_white"
    assert data["source"] == "中国非物质文化遗产网"
    assert data["source_url"] == "https://example.com/doc/1"
    assert data["collected_at"] == "2026-12-22T10:00:00Z"
    assert data["chunk_index"] == 0


def test_knowledge_doc_detail_not_found(env: ApiEnv) -> None:
    _, token = env.register_buyer(1)
    response = env.client.get("/api/v1/knowledge/docs/999", headers=auth_header(token))
    assert response.status_code == 404
    assert response.json()["code"] == 40401
    assert response.json()["errors"] == []


def test_knowledge_doc_detail_requires_auth(env: ApiEnv) -> None:
    response = env.client.get("/api/v1/knowledge/docs/1")
    assert response.status_code == 401
    assert response.json()["code"] == 40101


def test_knowledge_doc_detail_invalid_path_id(env: ApiEnv) -> None:
    _, token = env.register_buyer(1)
    response = env.client.get("/api/v1/knowledge/docs/abc", headers=auth_header(token))
    assert response.status_code == 400
    assert response.json()["code"] == 40001
    assert any(item["field"] == "path.doc_id" for item in response.json()["errors"])


def test_knowledge_requires_database_available(client: TestClient) -> None:
    response = client.get("/api/v1/knowledge/docs/1")
    assert response.status_code == 503
    assert response.json()["code"] == 50301
    assert response.json()["errors"] == []
