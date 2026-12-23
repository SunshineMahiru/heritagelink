"""对接意向、回复与状态流转请求模型（P3-29，接口规范 6.3~6.9）。"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PHONE_PATTERN = re.compile(r"^1[3-9]\d{9}$")
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PRICE_LIMIT = Decimal("99999999.99")
CONTACT_METHODS = ("phone", "email", "wechat", "other")
INTENTION_STATUSES = ("pending", "accepted", "rejected", "closed")
REPLY_MAX_LENGTH = 2000


class IntentionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=1000)
    contact_method: Literal["phone", "email", "wechat", "other"]
    contact_value: str = Field(min_length=1, max_length=100)
    quantity: int | None = Field(default=None, ge=1, le=100000)
    intended_price: Decimal | None = None
    expected_delivery_at: date | None = None

    @field_validator("message", "contact_value")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("内容不能为空")
        return stripped

    @field_validator("intended_price")
    @classmethod
    def validate_intended_price(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        if not value.is_finite():
            raise ValueError("期望单价必须为有限数值")
        if value < 0 or value > PRICE_LIMIT:
            raise ValueError("期望单价超出允许范围")
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ValueError("期望单价最多保留两位小数")
        return value

    @model_validator(mode="after")
    def validate_contact_value(self) -> IntentionCreateRequest:
        if self.contact_method == "phone" and not PHONE_PATTERN.match(self.contact_value):
            raise ValueError("请输入正确的大陆手机号")
        if self.contact_method == "email" and not EMAIL_PATTERN.match(self.contact_value):
            raise ValueError("请输入正确的邮箱地址")
        return self


class IntentionReplyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=REPLY_MAX_LENGTH)

    @field_validator("message")
    @classmethod
    def strip_message(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("回复内容不能为空")
        return stripped


class IntentionStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["accepted", "rejected", "closed"]
    expected_status: Literal["pending", "accepted", "rejected", "closed"]
    reason: str | None = Field(default=None, min_length=1, max_length=500)
    result: str | None = Field(default=None, min_length=1, max_length=2000)

    @field_validator("reason", "result")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("内容不能为空")
        return stripped

    @model_validator(mode="after")
    def validate_transition_payload(self) -> IntentionStatusUpdateRequest:
        if self.status == "accepted":
            if self.expected_status != "pending":
                raise ValueError("仅待处理意向可接受")
            if self.reason is not None or self.result is not None:
                raise ValueError("接受意向时 reason 与 result 必须为空")
        elif self.status == "rejected":
            if self.expected_status != "pending":
                raise ValueError("仅待处理意向可拒绝")
            if self.reason is None:
                raise ValueError("拒绝意向时必须填写原因")
            if self.result is not None:
                raise ValueError("拒绝意向时 result 必须为空")
        elif self.status == "closed":
            if self.expected_status != "accepted":
                raise ValueError("仅已接受意向可关闭")
            if self.result is None:
                raise ValueError("关闭意向时必须填写合作结果")
            if self.reason is not None:
                raise ValueError("关闭意向时 reason 必须为空")
        return self
