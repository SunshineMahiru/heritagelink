"""提示词版本注册表测试（P3-07）。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.agent import prompt_registry
from app.agent.prompt_registry import (
    CURRENT_PROMPT_VERSION,
    VALID_PROMPT_STATUSES,
    PromptRegistryError,
    compute_content_hash,
    get_prompt,
    list_prompts,
    normalize_prompt_text,
)

# 已登记的 v0.2 内容哈希清单：内容发生任何变化都必须升版并同步更新本清单
EXPECTED_V0_2_HASHES = {
    "analysis": "b96e9e90c6a1479bf7b95c426ba8b02ca44815a194232eec36a3f7c6fb598233",
    "market_match": "a5d8cfeaf73e7557ca6b87a5ba48d008396db881a8541296884196c99d0a64c5",
    "copywriting": "1372c54dd1682d7993abf8afd0304b5920aef1f600a67bdb902cded689091ab3",
    "chat": "23aede5d8b135e54090fdfd41fe6e50c589ae42859fd186ed868ba0c01806437",
}


def test_registry_lists_four_agent_types_in_order() -> None:
    prompts = list_prompts()

    assert [item.agent_type for item in prompts] == ["analysis", "market_match", "copywriting", "chat"]
    assert {item.prompt_version for item in prompts} == {CURRENT_PROMPT_VERSION}
    assert {item.status for item in prompts} <= VALID_PROMPT_STATUSES


def test_registered_hashes_match_manifest_and_file_content() -> None:
    for agent_type, expected_hash in EXPECTED_V0_2_HASHES.items():
        prompt = get_prompt(agent_type)

        assert prompt.content_hash == expected_hash
        assert prompt.content_hash == compute_content_hash(prompt.content)
        assert prompt.relative_path == f"{agent_type}/v0.2.md"
        assert prompt.created_at.endswith("Z")
        assert prompt.change_reason


def test_prompt_files_are_normalized_and_have_expected_entry() -> None:
    expected_prefixes = {
        "analysis": "你是遗脉平台的非遗作品分析智能体。",
        "market_match": "你是遗脉平台的市场匹配智能体。",
        "copywriting": "你是遗脉平台的非遗营销文案智能体。",
        "chat": "你是遗脉平台的通用对话智能体，",
    }
    for agent_type, prefix in expected_prefixes.items():
        prompt = get_prompt(agent_type)

        assert prompt.content.startswith(prefix)
        assert "\r" not in prompt.content
        assert prompt.content == prompt.content.rstrip("\n") + "\n"
        assert prompt.content.splitlines()[-1].strip() != ""
        assert prompt.baseline_cases
        assert all(case.startswith("P-0") for case in prompt.baseline_cases)


def test_baseline_cases_cover_static_review_scenarios() -> None:
    covered = {case for prompt in list_prompts() for case in prompt.baseline_cases}

    # P-01~P-08 为《智能体方案设计》3.5 节静态基线用例；通用对话 P-06 仅 P1
    assert covered == {f"P-0{index}" for index in range(1, 9)}
    assert get_prompt("chat").baseline_cases == ("P-06",)
    assert "P-08" not in get_prompt("chat").baseline_cases


def test_state_and_log_fields_do_not_expose_prompt_body() -> None:
    prompt = get_prompt("analysis")

    assert prompt.state_fields() == {"prompt_version": "v0.2"}
    assert prompt.log_fields() == {
        "agent_type": "analysis",
        "prompt_version": "v0.2",
        "prompt_hash": EXPECTED_V0_2_HASHES["analysis"],
    }
    assert all("你是" not in value for value in prompt.state_fields().values())
    assert all("你是" not in value for value in prompt.log_fields().values())


def test_unknown_agent_type_is_rejected() -> None:
    with pytest.raises(PromptRegistryError, match="未注册的智能体类型"):
        get_prompt("unknown")  # type: ignore[arg-type]


def test_hash_is_stable_across_line_endings_and_trailing_blank_lines() -> None:
    lf_text = "你是助手。\n## 约束\n- 不编造事实。"
    crlf_text = lf_text.replace("\n", "\r\n") + "\r\n\r\n"

    assert normalize_prompt_text(lf_text) == "你是助手。\n## 约束\n- 不编造事实。\n"
    assert normalize_prompt_text(crlf_text) == normalize_prompt_text(lf_text)
    assert compute_content_hash(lf_text) == compute_content_hash(crlf_text)
    assert compute_content_hash(lf_text) != compute_content_hash(lf_text + "\n- 新增约束")


def test_tampered_prompt_file_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copied = tmp_path / "prompts"
    shutil.copytree(prompt_registry.PROMPTS_DIR, copied)
    tampered = copied / "analysis" / "v0.2.md"
    tampered.write_text(tampered.read_text(encoding="utf-8") + "\n- 静默新增的约束\n", encoding="utf-8")

    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", copied)
    prompt_registry.clear_prompt_cache()
    try:
        with pytest.raises(PromptRegistryError, match="哈希不一致"):
            get_prompt("analysis")
    finally:
        prompt_registry.clear_prompt_cache()


def test_missing_prompt_file_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", tmp_path)
    prompt_registry.clear_prompt_cache()
    try:
        with pytest.raises(PromptRegistryError, match="提示词文件缺失"):
            list_prompts()
    finally:
        prompt_registry.clear_prompt_cache()
