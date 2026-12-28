"""认证接口请求/响应模型（P3-02，依据接口规范 v1.3 1.3、2.1~2.7 节）。"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

PHONE_PATTERN = re.compile(r"^1[3-9]\d{9}$")
USERNAME_PATTERN = r"^[A-Za-z0-9_]{3,50}$"
CODE_PATTERN = r"^\d{6}$"
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 64

CraftType = Literal["ceramic", "embroidery"]
SubTypeCode = Literal[
    "blue_and_white",
    "famille_rose",
    "underglaze_red",
    "ru_ware",
    "ge_ware",
    "ding_ware",
    "su_xiu",
    "xiang_xiu",
    "shu_xiu",
    "yue_xiu",
]
BuyerType = Literal["brand", "platform", "collector", "designer", "other"]
UserRole = Literal["admin", "inheritor", "buyer"]

# 与《工艺分类体系定义》v1.3 及数据库字典表一致：子类必须归属所选工艺大类。
SUB_TYPES_BY_CRAFT: dict[str, frozenset[str]] = {
    "ceramic": frozenset({"blue_and_white", "famille_rose", "underglaze_red", "ru_ware", "ge_ware", "ding_ware"}),
    "embroidery": frozenset({"su_xiu", "xiang_xiu", "shu_xiu", "yue_xiu"}),
}


class AuthModel(BaseModel):
    """认证接口公共模型配置：禁止未知字段、文本去首尾空白。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _validate_password_value(value: object) -> object:
    if not isinstance(value, str):
        return value
    if any(ch.isspace() for ch in value):
        raise ValueError("密码不得包含空白字符")
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValueError("密码必须至少包含一个字母和一个数字")
    return value


def _validate_optional_phone(value: str | None) -> str | None:
    if value is None:
        return None
    if not PHONE_PATTERN.match(value):
        raise ValueError("手机号格式不正确")
    return value


def _ensure_unique(values: list[str], label: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{label}不得包含重复元素")


class RegisterVerificationCodeRequest(AuthModel):
    """POST /auth/verification-codes 请求体。"""

    target_type: Literal["phone", "email"]
    target: str = Field(min_length=1, max_length=100)
    purpose: Literal["register"]

    @model_validator(mode="after")
    def validate_target(self) -> RegisterVerificationCodeRequest:
        if self.target_type == "phone":
            if not PHONE_PATTERN.match(self.target):
                raise ValueError("手机号格式不正确")
        else:
            try:
                normalized = validate_email(self.target, check_deliverability=False).normalized
            except EmailNotValidError as exc:
                raise ValueError("邮箱格式不正确") from exc
            self.target = normalized.lower()
        return self


class RegisterVerificationCodeResponse(BaseModel):
    challenge_id: int
    target_type: Literal["phone", "email"]
    target_masked: str
    expires_in: int
    resend_after: int


class AuthUser(BaseModel):
    """接口规范 2.1 AuthUser；phone/email 为脱敏值，响应不包含 password_hash。"""

    id: int
    username: str
    phone: str | None
    email: str | None
    role: UserRole
    avatar_url: str | None
    is_active: bool
    is_verified: bool
    cert_status: Literal["unverified", "pending", "verified"] | None
    created_at: str
    updated_at: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    user: AuthUser


class _RegisterBase(AuthModel):
    username: str = Field(min_length=3, max_length=50, pattern=USERNAME_PATTERN)
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    phone: str | None = None
    email: EmailStr | None = Field(default=None, max_length=100)
    challenge_id: int = Field(gt=0, le=2_147_483_647)
    verification_code: str = Field(pattern=CODE_PATTERN)

    @field_validator("password", mode="before")
    @classmethod
    def validate_password(cls, value: object) -> object:
        return _validate_password_value(value)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        return _validate_optional_phone(value)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr | None) -> str | None:
        return str(value).lower() if value is not None else None


class BuyerRegisterRequest(_RegisterBase):
    """role=buyer 的注册请求（discriminated union 分支）。"""

    role: Literal["buyer"]
    buyer_type: BuyerType
    interested_crafts: list[CraftType] = Field(min_length=1, max_length=2)
    company_name: str | None = Field(default=None, min_length=1, max_length=100)
    budget_range: str | None = Field(default=None, min_length=1, max_length=50)
    bio: str | None = Field(default=None, min_length=1, max_length=1000)

    @field_validator("interested_crafts")
    @classmethod
    def validate_interested_crafts(cls, value: list[str]) -> list[str]:
        _ensure_unique(value, "感兴趣工艺")
        return value

    @model_validator(mode="after")
    def validate_contact(self) -> BuyerRegisterRequest:
        if (self.phone is None) == (self.email is None):
            raise ValueError("手机号与邮箱必须且只能填写一个")
        return self


class InheritorRegisterRequest(_RegisterBase):
    """role=inheritor 的注册请求（discriminated union 分支）。"""

    role: Literal["inheritor"]
    real_name: str = Field(min_length=1, max_length=50)
    craft_types: list[CraftType] = Field(min_length=1, max_length=2)
    sub_types: list[SubTypeCode] = Field(min_length=1, max_length=10)
    region: str = Field(min_length=1, max_length=100)
    studio_name: str | None = Field(default=None, min_length=1, max_length=100)
    years_exp: int | None = Field(default=None, ge=0, le=80)
    bio: str | None = Field(default=None, min_length=1, max_length=2000)
    awards: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(default_factory=list, max_length=20)

    @field_validator("craft_types")
    @classmethod
    def validate_craft_types(cls, value: list[str]) -> list[str]:
        _ensure_unique(value, "工艺类型")
        return value

    @field_validator("awards")
    @classmethod
    def validate_awards(cls, value: list[str]) -> list[str]:
        _ensure_unique(value, "获奖经历")
        return value

    @model_validator(mode="after")
    def validate_contact_and_sub_types(self) -> InheritorRegisterRequest:
        if self.phone is None or self.email is not None:
            raise ValueError("传承人注册必须且只能填写手机号")
        _ensure_unique(self.sub_types, "工艺子类")
        allowed: set[str] = set()
        for craft_type in self.craft_types:
            allowed.update(SUB_TYPES_BY_CRAFT[craft_type])
        if any(sub_type not in allowed for sub_type in self.sub_types):
            raise ValueError("工艺子类必须属于所选工艺类型")
        return self


RegisterRequest = Annotated[BuyerRegisterRequest | InheritorRegisterRequest, Field(discriminator="role")]


class LoginRequest(AuthModel):
    """POST /auth/login 请求体。"""

    identifier: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)

    @field_validator("password", mode="before")
    @classmethod
    def validate_password(cls, value: object) -> object:
        return _validate_password_value(value)


class InheritorProfileOut(BaseModel):
    real_name: str
    craft_types: list[CraftType]
    sub_types: list[SubTypeCode]
    region: str | None
    studio_name: str | None
    years_exp: int | None
    bio: str | None
    awards: list[str]
    cert_status: Literal["unverified", "pending", "verified"]
    is_certified: bool
    cert_level: str | None


class BuyerProfileOut(BaseModel):
    buyer_type: BuyerType
    interested_crafts: list[CraftType]
    company_name: str | None
    budget_range: str | None
    bio: str | None


class MeResponse(BaseModel):
    user: AuthUser
    inheritor_profile: InheritorProfileOut | None
    buyer_profile: BuyerProfileOut | None


class UserProfileUpdateRequest(BaseModel):
    """当前用户基础资料局部更新：只接受非空展示字段；可空字段传 null 表示清空。"""

    model_config = ConfigDict(extra="forbid")

    real_name: str | None = Field(default=None, min_length=1, max_length=50)
    region: str | None = Field(default=None, min_length=1, max_length=100)
    studio_name: str | None = Field(default=None, min_length=1, max_length=100)
    company_name: str | None = Field(default=None, min_length=1, max_length=100)
    bio: str | None = Field(default=None, min_length=1, max_length=1000)
