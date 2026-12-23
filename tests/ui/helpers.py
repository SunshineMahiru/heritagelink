"""P4-04 UI 自动化公共辅助：登录与测试账号环境变量。账号与密码仅来自环境变量，不写入仓库。"""

from __future__ import annotations

import os
import re

import pytest
from playwright.sync_api import Page

UI_BASE_URL = os.getenv("UI_BASE_URL", "http://127.0.0.1:5173").rstrip("/")


def require_env(*names: str) -> list[str]:
    values = [os.getenv(name, "").strip() for name in names]
    missing = [name for name, value in zip(names, values) if not value]
    if missing:
        pytest.skip(f"缺少环境变量 {', '.join(missing)}（仅在当前终端设置，不写入仓库）")
    return values


def login(page: Page, username: str, password: str) -> None:
    page.goto(f"{UI_BASE_URL}/login")
    page.get_by_test_id("login-identifier").fill(username)
    page.get_by_test_id("login-password").fill(password)
    page.get_by_test_id("login-submit").click()
    page.wait_for_url(re.compile(r"/(works|buyer/works)"), timeout=15000)
