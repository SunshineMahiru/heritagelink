"""P3-32 网关构建函数在预算开关开启时的回归测试。"""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

from app.llm.router import MultiProviderGateway, build_gateway_from_settings_v2


def _settings(*, budget_enabled: bool) -> SimpleNamespace:
    providers = [
        {
            "name": "bailian-paid",
            "base_url": "https://dashscope.example/compatible-mode/v1",
            "api_key": "test-key",
            "text_models": ["qwen-max", "qwen-plus"],
            "vl_models": ["qwen3-vl-plus"],
            "thinking_disabled": False,
            "paid": True,
            "input_per_million": "2.4",
            "cached_input_per_million": "2.4",
            "output_per_million": "10",
            "price_version": "bailian-price-test-v1",
        }
    ]
    return SimpleNamespace(
        llm_providers_json=json.dumps(providers),
        llm_budget_enabled=budget_enabled,
        llm_session_token_limit=150000,
        llm_session_cost_limit="0.50",
        llm_user_daily_token_limit=1000000,
        llm_user_daily_cost_limit="10.0",
        llm_global_daily_cost_limit="25.0",
    )


def test_builder_with_budget_enabled_constructs_guard_without_type_error() -> None:
    gw = build_gateway_from_settings_v2(_settings(budget_enabled=True))
    assert isinstance(gw, MultiProviderGateway)
    budget = gw._budget
    assert budget is not None
    assert budget.price.version == "bailian-price-test-v1"
    assert budget._limits.session_token_limit == 150000
    assert budget._limits.session_cost_limit == Decimal("0.50")
    assert budget._limits.user_daily_token_limit == 1000000
    assert budget._limits.user_daily_cost_limit == Decimal("10.0")
    assert budget._limits.global_daily_cost_limit == Decimal("25.0")


def test_builder_with_budget_disabled_keeps_guard_none() -> None:
    gw = build_gateway_from_settings_v2(_settings(budget_enabled=False))
    assert isinstance(gw, MultiProviderGateway)
    assert gw._budget is None
