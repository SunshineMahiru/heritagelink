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

# 已登记的 v0.3 内容哈希清单：内容发生任何变化都必须升版并同步更新本清单
EXPECTED_V0_3_HASHES = {
    "analysis": "4ce3f39a2136b9718213813480990b35de1935383f4825b350269ac9808a3d1a",
    "market_match": "a8cd61411c89d0d3933393476fe153bedc0b93412f6bd07087878662e865e7d6",
    "copywriting": "4f732f863d8304f82fa1ee04b2e32259ec856a25af4b27ee64b234ff404d7944",
    "chat": "73b443bf70a30892db7daa70fa32efee0ba8474f5c2b512549710be995566b0e",
}


def test_registry_lists_four_agent_types_in_order() -> None:
    prompts = list_prompts()

    assert [item.agent_type for item in prompts] == ["analysis", "market_match", "copywriting", "chat"]
    assert {item.prompt_version for item in prompts} == {CURRENT_PROMPT_VERSION}
    assert {item.status for item in prompts} <= VALID_PROMPT_STATUSES


def test_registered_hashes_match_manifest_and_file_content() -> None:
    for agent_type, expected_hash in EXPECTED_V0_3_HASHES.items():
        prompt = get_prompt(agent_type)

        assert prompt.content_hash == expected_hash
        assert prompt.content_hash == compute_content_hash(prompt.content)
        assert prompt.relative_path == f"{agent_type}/v0.3.md"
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

    assert prompt.state_fields() == {"prompt_version": "v0.3"}
    assert prompt.log_fields() == {
        "agent_type": "analysis",
        "prompt_version": "v0.3",
        "prompt_hash": EXPECTED_V0_3_HASHES["analysis"],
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
    tampered = copied / "analysis" / "v0.3.md"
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


def test_v0_3_prompts_align_with_tool_schemas_and_review_proposals() -> None:
    """提示词 v0.3 与工具 JSON Schema、评审提案关键约束一致（静态校验）。"""

    from app.agent.tools import ToolRegistry

    registry = ToolRegistry.with_default_contracts()
    copywriting = get_prompt("copywriting").content
    generate_contract = registry.contract("generate_copywriting").parameters
    publish_contract = registry.contract("publish_work").parameters

    # copywriting：publish_work 6 个必填参数逐一出现在提示词中，且不再把 content_type 教成发布参数
    publish_required = set(publish_contract["required"])
    assert publish_required == {
        "work_id",
        "draft_id",
        "platform",
        "title",
        "content",
        "expected_draft_version",
    }
    for name in publish_required:
        assert name in copywriting, f"copywriting v0.3 缺少发布参数说明：{name}"
    assert "严禁自创 content_type" in copywriting
    assert "content_type" not in publish_contract["properties"]
    for value in publish_contract["properties"]["platform"]["enum"]:
        assert value in copywriting, f"copywriting v0.3 缺少 platform 枚举：{value}"

    # copywriting：generate_copywriting 的 versions/tone 英文枚举码全部显式映射
    versions_enum = generate_contract["properties"]["versions"]["items"]["enum"]
    tone_enum = generate_contract["properties"]["tone"]["enum"]
    assert set(versions_enum) == {"ecommerce", "social", "exhibition"}
    assert set(tone_enum) == {"plain", "warm", "professional"}
    for value in [*versions_enum, *tone_enum]:
        assert f'"{value}"' in copywriting, f"copywriting v0.3 缺少英文枚举码：{value}"
    for name in ("user_requirements", "base_revision"):
        assert name in generate_contract["properties"] and name in copywriting

    # analysis：去框架名/内部节点名，明确概率不等于准确率与空字段口径
    analysis = get_prompt("analysis").content
    assert "LangGraph" not in analysis
    assert "waiting_craft_confirmation" not in analysis
    assert "不等于真实分类准确率" in analysis
    assert "识别可靠" in analysis and "严禁" in analysis
    assert "grad_cam_urls 为空" in analysis and "style_tags 为空" in analysis
    assert "doc_id" in analysis and "chunk_id" in analysis

    # market_match：强制口径与静态样本声明，去掉内部节点/phase 标识混写
    market = get_prompt("market_match").content
    assert "样本价格区间中点中位数" in market
    assert "非实时" in market and "截止时间" in market
    assert "成交均价" in market and "严禁" in market
    for internal in ("querying", "waiting_pricing_inputs", "confirming"):
        assert internal not in market

    # chat：披露 degraded/search_mode/query_version，工艺概念先检索，区分 doc_id/chunk_id
    chat = get_prompt("chat").content
    for keyword in ("degraded", "search_mode", "query_version", "doc_id", "chunk_id"):
        assert keyword in chat
    assert "必须先调用 search_knowledge" in chat
    assert "截断" in chat


def test_publish_work_schema_rejects_prompt_v0_2_three_arg_call_and_accepts_six_args() -> None:
    """回归：v0.2 提示词教模型只传 3 个参数必然 INVALID_ARGUMENTS，新契约 6 参数通过。"""

    from app.agent.tools import ToolError, ToolRegistry, validate_arguments

    contract = ToolRegistry.with_default_contracts().contract("publish_work")
    with pytest.raises(ToolError) as exc_info:
        validate_arguments(
            contract,
            {"work_id": 12, "platform": "heritage_link", "content_type": "ecommerce"},
        )
    assert exc_info.value.code == "INVALID_ARGUMENTS"

    validate_arguments(
        contract,
        {
            "work_id": 12,
            "draft_id": 41,
            "platform": "heritage_link",
            "title": "青花缠枝莲纹梅瓶",
            "content": "手工绘制青花纹饰。",
            "expected_draft_version": 3,
        },
    )


def test_generate_copywriting_schema_accepts_prompt_v0_3_english_enums() -> None:
    from app.agent.tools import ToolRegistry, validate_arguments

    contract = ToolRegistry.with_default_contracts().contract("generate_copywriting")
    validate_arguments(
        contract,
        {
            "work_id": 12,
            "versions": ["ecommerce", "social"],
            "tone": "warm",
            "user_requirements": "语气温暖；拒绝未证实卖点",
            "base_revision": 3,
        },
    )
