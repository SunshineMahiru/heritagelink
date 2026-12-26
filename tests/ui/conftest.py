"""P4-04 UI 自动化测试 Playwright pytest 夹具（公开仓 tests/ui）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

ARTIFACTS_DIR = Path(os.getenv("UI_ARTIFACTS_DIR", str(Path(__file__).parent / "artifacts")))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo) -> Iterator[None]:
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    headless = os.getenv("UI_HEADLESS", "1") != "0"
    browser_name = os.getenv("UI_BROWSER", "chromium")
    channel = os.getenv("UI_BROWSER_CHANNEL") or None
    with sync_playwright() as playwright:
        browser_type = getattr(playwright, browser_name)
        launch_kwargs: dict[str, object] = {"headless": headless}
        if channel:
            launch_kwargs["channel"] = channel
        browser = browser_type.launch(**launch_kwargs)
        yield browser
        browser.close()


@pytest.fixture()
def context(browser: Browser) -> Iterator[BrowserContext]:
    context = browser.new_context(viewport={"width": 1920, "height": 1080}, locale="zh-CN")
    context.tracing.start(screenshots=True, snapshots=True, sources=False)
    yield context
    context.close()


@pytest.fixture()
def page(context: BrowserContext, request: pytest.FixtureRequest) -> Iterator[Page]:
    page = context.new_page()
    yield page
    rep_call = getattr(request.node, "rep_call", None)
    if rep_call is not None and rep_call.failed:
        ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
        safe_name = request.node.name.replace("/", "_")
        try:
            page.screenshot(path=str(ARTIFACTS_DIR / f"{safe_name}.png"), full_page=True)
        finally:
            context.tracing.stop(path=str(ARTIFACTS_DIR / f"{safe_name}-trace.zip"))
    page.close()
