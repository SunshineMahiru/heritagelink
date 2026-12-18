"""接口自动化测试公共夹具。

在仓库根目录执行：``pytest tests/api``。
夹具只依赖后端应用工厂，不连接真实数据库、Redis 或对象存储。
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

TEST_ORIGIN = "http://localhost:5173"


@pytest.fixture()
def settings() -> Settings:
    """测试配置：不读取本机 ``.env``，默认不配置数据库连接。"""

    return Settings(_env_file=None, app_env="test", cors_origins=TEST_ORIGIN, database_url=None)


@pytest.fixture()
def client(settings: Settings) -> Iterator[TestClient]:
    """未认证客户端，用于接口基线、参数异常与权限异常场景。"""

    with TestClient(create_app(settings)) as test_client:
        yield test_client
