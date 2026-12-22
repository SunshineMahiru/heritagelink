"""市场与定价接口请求模型（P3-09，接口规范 6.10 / 6.11）。"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MONEY_LIMIT = Decimal("99999999.99")
RATE_LIMIT = Decimal("999999.99")


def _validate_decimal(value: Decimal, maximum: Decimal, label: str) -> Decimal:
    if not value.is_finite():
        raise ValueError(f"{label}必须为有限数值")
    if value < 0 or value > maximum:
        raise ValueError(f"{label}超出允许范围")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError(f"{label}最多保留两位小数")
    return value


class PricingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    work_id: int = Field(ge=1)
    material_cost: Decimal
    hours_spent: Decimal
    hourly_rate: Decimal | None = None
    complexity_score: float | None = Field(default=None, ge=0, le=100)

    @field_validator("material_cost")
    @classmethod
    def validate_material_cost(cls, value: Decimal) -> Decimal:
        return _validate_decimal(value, MONEY_LIMIT, "材料成本")

    @field_validator("hours_spent")
    @classmethod
    def validate_hours(cls, value: Decimal) -> Decimal:
        return _validate_decimal(value, Decimal("100000"), "工时")

    @field_validator("hourly_rate")
    @classmethod
    def validate_hourly_rate(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _validate_decimal(value, RATE_LIMIT, "小时费率")


class ConfirmPricingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price_min: Decimal
    price_max: Decimal
    note: str | None = None
    expected_work_status: Literal["analyzed"]

    @field_validator("price_min", "price_max")
    @classmethod
    def validate_price(cls, value: Decimal) -> Decimal:
        return _validate_decimal(value, MONEY_LIMIT, "价格")

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str | None) -> str | None:
        if value is not None and not 1 <= len(value) <= 1000:
            raise ValueError("备注长度须为 1~1000 字符")
        return value

    @model_validator(mode="after")
    def validate_range(self) -> ConfirmPricingRequest:
        if self.price_max < self.price_min:
            raise ValueError("最高价格不能小于最低价格")
        return self
