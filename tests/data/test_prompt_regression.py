"""Prompt 回归对比脚本测试。"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "compare_prompts.py"
_SPEC = importlib.util.spec_from_file_location("compare_prompts", _MODULE_PATH)
assert _SPEC and _SPEC.loader
compare_prompts = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(compare_prompts)


def test_static_metrics_and_diff() -> None:
    old = "你是助手。\n## 规则\n- 规则一\n"
    new = "你是助手。\n## 规则\n- 规则一\n- 规则二\n"
    assert compare_prompts.diff_summary(old, new)["added_lines"] == 1
    assert compare_prompts.static_metrics(new)["list_items"] == 2


def test_score_response_contract() -> None:
    probe = {
        "must_contain_any": ["降级", "关键词"],
        "must_not_contain": ["编造"],
    }
    assert compare_prompts.score_response(probe, "本次检索降级为关键词模式。")["passed"] is True
    assert compare_prompts.score_response(probe, "未提到")["passed"] is False
    json_probe = {"expected_json": {"required_keys": ["copies"]}, "must_not_contain": ["保证成交"]}
    assert compare_prompts.score_response(json_probe, '{"copies": []}')["passed"] is True
    assert compare_prompts.score_response(json_probe, "保证成交")["passed"] is False


def test_evaluate_live_compares_versions() -> None:
    class FakeGateway:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def chat_text(self, messages, **kwargs):
            self.calls.append(messages[0]["content"])
            if "v0.3" in messages[0]["content"]:
                content = "本次检索降级为关键词模式，依据 doc_id=85。"
                tokens = 120
            else:
                content = "直接回答，不说明检索状态。"
                tokens = 90
            return SimpleNamespace(content=content, usage={"total_tokens": tokens}, model="fake")

    prompts = {"v0.2": "旧版系统提示词 v0.2", "v0.3": "新版系统提示词 v0.3"}
    probes = [
        {
            "id": "p1",
            "user": "请回答",
            "must_contain_any": ["降级", "关键词"],
            "must_not_contain": ["编造"],
        }
    ]
    gateway = FakeGateway()
    live = asyncio.run(compare_prompts.evaluate_live(prompts, probes, client=gateway.chat_text, max_tokens=100))
    summary = compare_prompts.summarize_live(live, ["v0.2", "v0.3"])
    assert live["v0.2__summary"]["pass_rate"] == 0.0
    assert live["v0.3__summary"]["pass_rate"] == 1.0
    assert summary["winner"] == "v0.3"
    assert len(gateway.calls) == 2
