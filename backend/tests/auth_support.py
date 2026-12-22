"""认证接口测试公共夹具：内存 Store、固定时钟与请求构造辅助函数。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.auth import get_auth_service
from app.core.config import Settings
from app.core.rate_limit import InMemoryRateLimiter
from app.core.security import REFRESH_COOKIE_NAME, InMemoryRevocationStore
from app.main import create_app
from app.services.auth import AuthService
from tests.auth_fakes import InMemoryAuthStore, MutableClock

TEST_ORIGIN = "http://localhost:5173"


class AuthEnv:
    def __init__(self) -> None:
        self.clock = MutableClock()
        self.settings = Settings(
            _env_file=None,
            app_env="test",
            cors_origins=TEST_ORIGIN,
            jwt_secret_key="test-secret-key-for-auth-api-tests",
        )
        self.store = InMemoryAuthStore()
        self.limiter = InMemoryRateLimiter(clock=lambda: self.clock.now.timestamp())
        self.revocation = InMemoryRevocationStore()
        self.app = create_app(self.settings)
        self.verification_channel = self.app.state.verification_channel
        self.service = AuthService(
            settings=self.settings,
            store=self.store,
            limiter=self.limiter,
            revocation=self.revocation,
            clock=self.clock,
            verification_channel=self.verification_channel,
        )
        self.app.dependency_overrides[get_auth_service] = lambda: self.service
        self.client = TestClient(self.app)

    def new_client(self) -> TestClient:
        """新建不带 Cookie 罐的客户端，用于手动携带指定 Refresh Token。"""

        return TestClient(self.app)

    def close(self) -> None:
        self.client.close()


def buyer_payload(**overrides) -> dict:
    payload = {
        "role": "buyer",
        "username": "buyer_01",
        "password": "Craft2026",
        "email": "buyer01@example.com",
        "challenge_id": 1,
        "verification_code": "000000",
        "buyer_type": "collector",
        "interested_crafts": ["ceramic"],
        "company_name": "青瓷研究所",
        "budget_range": "5000-12000",
        "bio": None,
    }
    payload.update(overrides)
    return payload


def inheritor_payload(**overrides) -> dict:
    payload = {
        "role": "inheritor",
        "username": "artist_01",
        "password": "Craft2026",
        "phone": "13800138000",
        "challenge_id": 1,
        "verification_code": "000000",
        "real_name": "张三",
        "craft_types": ["ceramic", "embroidery"],
        "sub_types": ["blue_and_white", "su_xiu"],
        "region": "江西景德镇",
        "studio_name": "景德镇工作室",
        "years_exp": 12,
        "bio": "从事青花瓷创作",
        "awards": ["省级非遗传承人"],
    }
    payload.update(overrides)
    return payload


def request_code(client: TestClient, target_type: str, target: str):
    return client.post(
        "/api/v1/auth/verification-codes",
        json={"target_type": target_type, "target": target, "purpose": "register"},
    )


def stub_code(client: TestClient, target_type: str, target: str) -> str:
    """从非生产测试通道取最近一次投递的验证码（不经 API 响应返回）。"""

    code = client.app.state.verification_channel.latest_code(target_type=target_type, target=target, purpose="register")
    assert code is not None, "测试通道未取到验证码"
    return code


def register_buyer(client: TestClient, **overrides):
    email = overrides.get("email", "buyer01@example.com")
    if overrides.get("challenge_id") is None:
        code_response = request_code(client, "email", email)
        assert code_response.status_code == 202, code_response.text
        overrides["challenge_id"] = code_response.json()["data"]["challenge_id"]
    if overrides.get("verification_code") is None:
        overrides["verification_code"] = stub_code(client, "email", email)
    return client.post("/api/v1/auth/register", json=buyer_payload(**overrides))


def register_inheritor(client: TestClient, **overrides):
    phone = overrides.get("phone", "13800138000")
    if overrides.get("challenge_id") is None:
        code_response = request_code(client, "phone", phone)
        assert code_response.status_code == 202, code_response.text
        overrides["challenge_id"] = code_response.json()["data"]["challenge_id"]
    if overrides.get("verification_code") is None:
        overrides["verification_code"] = stub_code(client, "phone", phone)
    return client.post("/api/v1/auth/register", json=inheritor_payload(**overrides))


def refresh_token_from(response) -> str:
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{REFRESH_COOKIE_NAME}="):
            return header.split(";", 1)[0].split("=", 1)[1]
    raise AssertionError("响应未设置 Refresh Token Cookie")


def clearing_cookies(response) -> list[str]:
    return [
        header
        for header in response.headers.get_list("set-cookie")
        if header.startswith(f"{REFRESH_COOKIE_NAME}=") and "Max-Age=0" in header
    ]
