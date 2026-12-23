"""发布管理请求模型（P3-10，接口规范 7.2~7.8）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ContentType = Literal["ecommerce", "social", "exhibition"]
CONTENT_TYPES = ("ecommerce", "social", "exhibition")
DRAFT_STATUSES = ("draft", "pending", "approved", "rejected", "published")
PUBLISH_STATUSES = ("draft", "pending", "approved", "published", "failed", "rejected")
PLATFORMS = ("heritage_link", "external_manual")


def _clean_text(value: str, *, field: str, min_length: int, max_length: int) -> str:
    cleaned = value.strip()
    if not min_length <= len(cleaned) <= max_length:
        raise ValueError(f"{field}长度须为 {min_length}~{max_length} 字符")
    return cleaned


class GenerateCopyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_id: int = Field(ge=1)
    versions: list[ContentType] | None = None
    instructions: str | None = None

    @field_validator("versions")
    @classmethod
    def validate_versions(cls, value: list[ContentType] | None) -> list[ContentType] | None:
        if value is None:
            return None
        if len(value) < 2 or len(value) > 3:
            raise ValueError("文案版本须为 2~3 项")
        if len(set(value)) != len(value):
            raise ValueError("文案版本不得重复")
        return value

    @field_validator("instructions")
    @classmethod
    def validate_instructions(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_text(value, field="补充要求", min_length=1, max_length=1000)


class DraftCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_id: int = Field(ge=1)
    content_type: ContentType
    title: str
    content: str
    tone: str | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _clean_text(value, field="标题", min_length=1, max_length=200)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        return _clean_text(value, field="文案正文", min_length=1, max_length=20000)

    @field_validator("tone")
    @classmethod
    def validate_tone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_text(value, field="语气说明", min_length=1, max_length=50)


class DraftUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    content: str | None = None
    tone: str | None = None
    version: int = Field(ge=1)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_text(value, field="标题", min_length=1, max_length=200)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_text(value, field="文案正文", min_length=1, max_length=20000)

    @field_validator("tone")
    @classmethod
    def validate_tone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_text(value, field="语气说明", min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_required_fields(self) -> DraftUpdateRequest:
        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("标题不能为空")
        if "content" in self.model_fields_set and self.content is None:
            raise ValueError("文案正文不能为空")
        if self.title is None and self.content is None:
            raise ValueError("标题与文案正文至少提供一项")
        return self


class DraftRejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = None
    expected_status: Literal["draft", "rejected"]

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_text(value, field="拒绝原因", min_length=1, max_length=500)


class PublishConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_id: int = Field(ge=1)
    draft_id: int = Field(ge=1)
    expected_draft_version: int = Field(ge=1)
    platform: Literal["heritage_link", "external_manual"]
    title: str
    content: str

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _clean_text(value, field="标题", min_length=1, max_length=200)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        return _clean_text(value, field="文案正文", min_length=1, max_length=20000)
