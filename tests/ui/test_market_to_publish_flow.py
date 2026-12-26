"""P4-04 UI 自动化流程 2：市场匹配到发布（测试计划 4.4）。

流程：登录传承人 → 打开已完成分析的作品市场匹配页 → 填写材料成本/工时生成定价建议 →
确认定价区间（analyzed → matched）→ 生成文案并等待 ≥2 版草稿 → 编辑并保存 →
确认发布到遗脉平台或外部手工复制 → 切换买家账号浏览已发布作品、查看详情并提交对接意向。
需要预置已分析作品 ``UI_SEED_WORK_ID``（属于传承人测试账号），缺省时跳过，不伪造数据。
"""

from __future__ import annotations

import os
import uuid

import pytest
from playwright.sync_api import expect

from helpers import UI_BASE_URL, login, require_env


def _require_seed_work() -> tuple[str, str, str]:
    username, password, work_id = require_env(
        "UI_INHERITOR_USERNAME", "UI_INHERITOR_PASSWORD", "UI_SEED_WORK_ID"
    )
    return username, password, work_id


@pytest.mark.flow2
def test_market_to_publish_flow(page) -> None:
    username, password, work_id = _require_seed_work()
    platform = os.getenv("UI_PUBLISH_PLATFORM", "heritage_link")

    login(page, username, password)
    page.goto(f"{UI_BASE_URL}/works/{work_id}/market")
    expect(page.get_by_test_id("market-match-root")).to_be_visible(timeout=15000)
    expect(page.get_by_text("非实时行情").first).to_be_visible()

    page.get_by_test_id("material-cost-input").fill(os.getenv("UI_MATERIAL_COST", "320.00"))
    page.get_by_test_id("hours-spent-input").fill(os.getenv("UI_HOURS_SPENT", "36"))
    page.get_by_test_id("create-pricing-button").click()
    expect(page.get_by_text("建议定价")).to_be_visible(timeout=30000)

    page.get_by_test_id("confirm-pricing-button").click()
    expect(page.get_by_text("已确认定价")).to_be_visible(timeout=30000)

    page.get_by_role("button", name="去确认文案与发布").click()
    expect(page.get_by_test_id("copy-publish-root")).to_be_visible(timeout=15000)

    page.get_by_test_id("generate-copy-button").click()
    # 生成完成后草稿卡片出现；等待至少 2 版文案
    expect(page.get_by_text("文案版本（共")).to_be_visible(timeout=15000)
    copy_timeout_ms = int(os.getenv("UI_COPY_TIMEOUT_MS", "120000"))
    # 等待至少 2 版草稿渲染完成（模板降级为 3 版，LLM 模式可能为 2~3 版）
    page.locator(".draft-card").nth(1).wait_for(state="visible", timeout=copy_timeout_ms)
    assert page.locator(".draft-card").count() >= 2

    first_draft = page.locator(".draft-card").first
    first_draft.click()
    # 编辑面板的正文输入框（页面上方另有“额外要求”文本域，不能用 textarea.first 定位）
    page.get_by_test_id("draft-content-input").fill(f"UI 自动化修改文案-{uuid.uuid4().hex[:6]}")
    page.get_by_test_id("save-draft-button").click()
    expect(page.get_by_text("已保存，当前版本")).to_be_visible(timeout=15000)

    if platform == "external_manual":
        page.get_by_text("外部平台（生成文案 + 一键复制，人工发布）").click()
    page.get_by_test_id("confirm-publish-button").click()
    if platform == "external_manual":
        expect(page.get_by_role("button", name="一键复制外部平台文案")).to_be_visible(timeout=30000)
    else:
        expect(page.get_by_text("作品已发布到遗脉平台")).to_be_visible(timeout=30000)


@pytest.mark.flow2
def test_buyer_browse_and_submit_intention(page) -> None:
    buyer_user, buyer_password = require_env("UI_BUYER_USERNAME", "UI_BUYER_PASSWORD")
    work_id = os.getenv("UI_SEED_WORK_ID", "").strip()
    if not work_id:
        pytest.skip("需要 UI_SEED_WORK_ID 指向已发布作品（可由 flow2 发布流程产生）")

    login(page, buyer_user, buyer_password)
    expect(page.get_by_test_id("buyer-browse-root")).to_be_visible(timeout=15000)
    page.get_by_test_id("buyer-keyword-input").fill(os.getenv("UI_BUYER_KEYWORD", ""))
    page.get_by_role("button", name="搜索").click()
    page.goto(f"{UI_BASE_URL}/buyer/works/{work_id}")
    expect(page.get_by_test_id("buyer-detail-root")).to_be_visible(timeout=15000)
    expect(page.get_by_text("已发布").first).to_be_visible()

    page.get_by_test_id("intention-message").fill("UI 自动化对接意向：希望采购用于品牌联名开发")
    page.get_by_test_id("intention-contact-value").fill(os.getenv("UI_BUYER_CONTACT", "13800138000"))
    page.get_by_test_id("submit-intention").click()
    # 提交成功后页面结果提示与全局消息提示都会包含“对接意向已提交”，用 .first 避免严格模式冲突
    expect(page.get_by_text("对接意向已提交").or_(page.get_by_text("待处理的对接意向")).first).to_be_visible(
        timeout=30000
    )
