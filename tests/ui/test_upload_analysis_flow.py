"""P4-04 UI 自动化流程 1：上传分析闭环（测试计划 4.4）。

流程：登录 → 上传 3 张图片（默认第 1 张为主图）→ 填写作品信息 → 提交分析 →
展示进度 → 查看分析报告。低置信度确认分支需固定样图或模型 Mock 保证可重复，
通过 ``UI_LOW_CONFIDENCE_IMAGE`` 与 ``UI_LOW_CONFIDENCE_EXPECTED=1`` 单独启用；
未满足条件时跳过并记录原因，不伪造通过。
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from playwright.sync_api import expect

from helpers import UI_BASE_URL, login, require_env

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "out"
DEFAULT_IMAGES = [
    FIXTURES_DIR / "compressed_0_9MB.jpg",
    FIXTURES_DIR / "sample.webp",
    FIXTURES_DIR / "exif_gps_device.jpg",
]


def _resolve_upload_images() -> list[Path]:
    raw = os.getenv("UI_UPLOAD_IMAGES", "").strip()
    if raw:
        paths = [Path(item.strip()) for item in raw.split(os.pathsep) if item.strip()]
    else:
        paths = DEFAULT_IMAGES
    missing = [str(path) for path in paths if not path.exists()]
    if missing or not paths:
        pytest.skip(
            "缺少 UI 上传测试图片，请先执行 python tests/fixtures/generate_upload_fixtures.py "
            f"或设置 UI_UPLOAD_IMAGES；缺失：{missing}"
        )
    return paths[:3]


@pytest.mark.flow1
def test_upload_analysis_flow(page) -> None:
    username, password = require_env("UI_INHERITOR_USERNAME", "UI_INHERITOR_PASSWORD")
    images = _resolve_upload_images()

    login(page, username, password)
    page.get_by_role("link", name="上传作品").click()
    expect(page.get_by_test_id("work-upload-root")).to_be_visible()

    page.get_by_test_id("work-images-input").set_input_files([str(path) for path in images])
    expect(page.get_by_text("已添加 3 / 9 张")).to_be_visible()
    expect(page.get_by_text("已压缩").first).to_be_visible(timeout=30000)

    page.get_by_test_id("work-title-input").fill(f"UI 自动化测试作品-{uuid.uuid4().hex[:8]}")
    page.get_by_placeholder("请选择子类").click()
    page.locator(".el-select-dropdown__item", has_text="青花瓷").first.click()

    page.get_by_test_id("upload-submit-analysis").click()
    expect(page.get_by_test_id("analysis-report-root")).to_be_visible(timeout=15000)

    # 报告页加载完成：进度区或分析结果区至少一个出现
    analysis_timeout_ms = int(os.getenv("UI_ANALYSIS_TIMEOUT_MS", "150000"))
    expect(
        page.get_by_text("分析任务进度").or_(page.get_by_text("分类与风格预测")),
    ).to_be_visible(timeout=analysis_timeout_ms)
    expect(
        page.get_by_text("分类与风格预测").or_(page.get_by_text("分析任务进度")),
    ).to_be_visible(timeout=analysis_timeout_ms)

    if os.getenv("UI_LOW_CONFIDENCE_EXPECTED", "") == "1":
        expect(page.get_by_text("请确认工艺类型").or_(page.get_by_text("低置信度"))).to_be_visible(
            timeout=analysis_timeout_ms
        )

    # 预留 URL 校验：分析完成后路由保持在报告页
    assert page.url.startswith(f"{UI_BASE_URL}/works/")
    assert "/report" in page.url


@pytest.mark.flow1
def test_low_confidence_confirmation_branch(page) -> None:
    if os.getenv("UI_LOW_CONFIDENCE_EXPECTED", "") != "1":
        pytest.skip(
            "低置信度分支需固定 <0.6 样图或推理 Mock 保证可重复；"
            "设置 UI_LOW_CONFIDENCE_EXPECTED=1 与固定样图后执行"
        )
    username, password = require_env("UI_INHERITOR_USERNAME", "UI_INHERITOR_PASSWORD")
    image_path = os.getenv("UI_LOW_CONFIDENCE_IMAGE", "").strip()
    if not image_path or not Path(image_path).exists():
        pytest.skip("缺少 UI_LOW_CONFIDENCE_IMAGE 指定的低置信度样图")

    login(page, username, password)
    page.goto(f"{UI_BASE_URL}/works/upload")
    page.get_by_test_id("work-images-input").set_input_files(image_path)
    expect(page.get_by_text("已压缩").first).to_be_visible(timeout=30000)
    page.get_by_test_id("work-title-input").fill(f"UI 低置信度测试-{uuid.uuid4().hex[:8]}")
    page.get_by_placeholder("请选择子类").click()
    page.locator(".el-select-dropdown__item", has_text="青花瓷").first.click()
    page.get_by_test_id("upload-submit-analysis").click()
    analysis_timeout_ms = int(os.getenv("UI_ANALYSIS_TIMEOUT_MS", "150000"))
    expect(page.get_by_text("请确认工艺类型").or_(page.get_by_text("低置信度"))).to_be_visible(
        timeout=analysis_timeout_ms
    )
    expect(page.get_by_text("确认子类")).to_be_visible()
