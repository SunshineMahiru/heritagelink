"""智能体评测脚本打分函数测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "eval_agent.py"
_SPEC = importlib.util.spec_from_file_location("eval_agent", _MODULE_PATH)
assert _SPEC and _SPEC.loader
eval_agent = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(eval_agent)


def test_score_task_checks_status_tools_and_content() -> None:
    task = {
        "id": "T01",
        "message": "青花瓷分水技法是什么？",
        "expected_tools": ["search_knowledge"],
        "must_contain": ["分水"],
        "forbidden": ["价格"],
    }
    session = {"status": "completed"}
    messages = [{"sender": "agent", "content": "青花瓷分水通过料水浓淡形成层次。"}]
    tool_calls = [{"tool_name": "search_knowledge", "tokens_used": 120}]
    result = eval_agent.score_task(task, session=session, messages=messages, tool_calls=tool_calls)
    assert result["success"] is True
    assert result["tool_tokens"] == 120

    failed = eval_agent.score_task(
        task,
        session={"status": "failed"},
        messages=[{"sender": "agent", "content": "价格说明"}],
        tool_calls=[],
    )
    assert failed["success"] is False
    assert failed["status_ok"] is False
    assert failed["tool_accuracy"] is False
    assert failed["content_ok"] is False


def test_summarize_success_rate() -> None:
    summary = eval_agent.summarize(
        [
            {"success": True, "tool_accuracy": True, "tool_tokens": 10},
            {"success": False, "tool_accuracy": True, "tool_tokens": 30},
        ]
    )
    assert summary["total"] == 2
    assert summary["success_rate"] == 0.5
    assert summary["tool_accuracy"] == 1.0
    assert summary["avg_tool_tokens"] == 20.0
