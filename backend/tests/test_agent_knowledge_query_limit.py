"""检索工具契约与服务查询长度上限（200 字符）一致性回归测试。"""

from __future__ import annotations

import pytest

from app.agent.tools import ToolError, default_contracts, validate_arguments


def _search_contract():
    contracts = [c for c in default_contracts() if c.name == "search_knowledge"]
    assert len(contracts) == 1
    return contracts[0]


def test_search_knowledge_schema_max_length_matches_service_limit() -> None:
    contract = _search_contract()
    query_schema = contract.parameters["properties"]["query"]
    assert query_schema["minLength"] == 1
    assert query_schema["maxLength"] == 200


def test_search_knowledge_arguments_accept_200_and_reject_201_chars() -> None:
    contract = _search_contract()
    validate_arguments(contract, {"query": "青" * 200, "craft_type": "ceramic", "top_k": 3})
    with pytest.raises(ToolError) as exc_info:
        validate_arguments(contract, {"query": "青" * 201, "craft_type": "ceramic", "top_k": 3})
    assert exc_info.value.code == "INVALID_ARGUMENTS"
