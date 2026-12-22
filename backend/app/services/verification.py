"""注册验证码发送通道（P3-02）：非生产测试桩与真实网关占位。

- 验证码由服务端使用 ``secrets`` 随机生成 6 位数字，业务层只保存 SHA-256 摘要；
- ``stub`` 通道仅用于开发/测试，把最近投递保存在进程内存中供测试通道取码，
  不写日志、不进入 API 响应；生产环境由配置校验禁止使用；
- 真实短信/邮件网关尚未接入，``gateway`` 通道按依赖不可用处理（50301）。
"""

from __future__ import annotations

import secrets
from collections import deque
from dataclasses import dataclass

CODE_LENGTH = 6
CODE_SPACE = 10**CODE_LENGTH


def generate_verification_code() -> str:
    """随机生成 6 位数字验证码（保留前导零）。"""

    return f"{secrets.randbelow(CODE_SPACE):0{CODE_LENGTH}d}"


@dataclass(frozen=True)
class StubDelivery:
    target_type: str
    target: str
    purpose: str
    code: str


class StubVerificationChannel:
    """非生产测试通道：内存保存最近投递供测试取码，不持久化、不写日志。"""

    def __init__(self, max_deliveries: int = 200) -> None:
        self._deliveries: deque[StubDelivery] = deque(maxlen=max_deliveries)

    def generate_code(self) -> str:
        return generate_verification_code()

    def deliver(self, *, target_type: str, target: str, purpose: str, code: str) -> None:
        self._deliveries.append(StubDelivery(target_type=target_type, target=target, purpose=purpose, code=code))

    def latest_code(self, *, target_type: str, target: str, purpose: str = "register") -> str | None:
        for delivery in reversed(self._deliveries):
            if delivery.target_type == target_type and delivery.target == target and delivery.purpose == purpose:
                return delivery.code
        return None

    @property
    def deliveries(self) -> tuple[StubDelivery, ...]:
        return tuple(self._deliveries)
