"""作品接口请求模型（P3-03，接口规范 3.2 / 3.7 / 3.9）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CRAFT_SUB_TYPES: dict[str, frozenset[str]] = {
    "ceramic": frozenset({"blue_and_white", "famille_rose"}),
    "embroidery": frozenset({"su_xiu", "xiang_xiu"}),
}
STYLE_TAGS: dict[str, frozenset[str]] = {
    "ceramic": frozenset(
        {"traditional_pattern", "modern_minimalist", "antique_replica", "artistic_innovation", "functional_ware"}
    ),
    "embroidery": frozenset(
        {"realistic_delicate", "freehand_abstract", "traditional_theme", "modern_theme", "double_sided"}
    ),
}
WORK_STATUSES = ("draft", "analyzing", "analyzed", "matched", "published", "archived")
EDITABLE_STATUSES = frozenset({"draft", "analyzed", "matched"})
DELETABLE_STATUSES = frozenset({"draft", "archived"})
CraftType = Literal["ceramic", "embroidery"]


def _clean_title(value: str) -> str:
    cleaned = value.strip()
    if not 1 <= len(cleaned) <= 200:
        raise ValueError("标题长度须为 1~200 字符")
    if all(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("标题不得只含控制字符")
    return cleaned


def _clean_description(value: str | None) -> str | None:
    if value is None:
        return None
    if not 1 <= len(value) <= 5000:
        raise ValueError("作品描述长度须为 1~5000 字符")
    return value


def _clean_style_tags(value: list[str]) -> list[str]:
    if len(value) > 5 or len(set(value)) != len(value):
        raise ValueError("风格标签最多 5 项且不得重复")
    for tag in value:
        if not 1 <= len(tag) <= 50:
            raise ValueError("风格标签长度须为 1~50 字符")
    return value


def _clean_image_ids(value: list[int]) -> list[int]:
    if not 1 <= len(value) <= 9 or len(set(value)) != len(value):
        raise ValueError("图片数量须为 1~9 张且不得重复")
    if any(item <= 0 for item in value):
        raise ValueError("图片 ID 必须为正整数")
    return value


class WorkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    description: str | None = None
    craft_type: CraftType
    sub_type: str | None = None
    style_tags: list[str] = Field(default_factory=list)
    image_ids: list[int]

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _clean_title(value)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _clean_description(value)

    @field_validator("style_tags")
    @classmethod
    def validate_style_tags(cls, value: list[str]) -> list[str]:
        return _clean_style_tags(value)

    @field_validator("image_ids")
    @classmethod
    def validate_image_ids(cls, value: list[int]) -> list[int]:
        return _clean_image_ids(value)

    @model_validator(mode="after")
    def validate_craft_relations(self) -> WorkCreateRequest:
        if self.sub_type is None or self.sub_type not in CRAFT_SUB_TYPES[self.craft_type]:
            raise ValueError("P0 必须提供属于当前工艺的有效子类编码")
        unknown = [tag for tag in self.style_tags if tag not in STYLE_TAGS[self.craft_type]]
        if unknown:
            raise ValueError("风格标签不属于当前工艺")
        return self


class WorkUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    description: str | None = None
    craft_type: CraftType | None = None
    sub_type: str | None = None
    style_tags: list[str] | None = None
    image_ids: list[int] | None = None
    version: int = Field(ge=1)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        return _clean_title(value) if value is not None else None

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _clean_description(value)

    @field_validator("style_tags")
    @classmethod
    def validate_style_tags(cls, value: list[str] | None) -> list[str] | None:
        return _clean_style_tags(value) if value is not None else None

    @field_validator("image_ids")
    @classmethod
    def validate_image_ids(cls, value: list[int] | None) -> list[int] | None:
        return _clean_image_ids(value) if value is not None else None

    @model_validator(mode="after")
    def validate_at_least_one_field(self) -> WorkUpdateRequest:
        mutable = {"title", "description", "craft_type", "sub_type", "style_tags", "image_ids"}
        if not mutable.intersection(self.model_fields_set):
            raise ValueError("至少提供一个可修改字段")
        return self


class WorkUnpublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = None
    expected_status: Literal["published"]

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not 1 <= len(value) <= 500:
            raise ValueError("下架原因长度须为 1~500 字符")
        return value
