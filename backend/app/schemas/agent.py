"""智能体、人工确认与作品分析接口请求模型（P3-28，接口规范 3.10 / 4.2~4.10）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SESSION_TYPES = ("analysis", "market_match", "copywriting", "chat")
AGENT_STATUSES = ("active", "paused", "completed", "failed", "interrupted")
AGENT_PHASES = (
    "created",
    "queued",
    "preparing",
    "analyzing",
    "waiting_craft_confirmation",
    "searching",
    "generating",
    "querying",
    "matching",
    "waiting_pricing_inputs",
    "pricing",
    "confirming",
    "copywriting",
    "reviewing",
    "publishing",
    "completed",
    "failed",
)


def _clean_message(value: str) -> str:
    cleaned = value.strip()
    if not 1 <= len(cleaned) <= 4000:
        raise ValueError("消息长度须为 1~4000 字符")
    return cleaned


class AgentSessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_id: int | None = Field(default=None, ge=1)
    session_type: Literal["analysis", "market_match", "copywriting", "chat"]
    message: str | None = None

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_message(value)

    @model_validator(mode="after")
    def validate_conditions(self) -> AgentSessionCreateRequest:
        if self.session_type in {"analysis", "market_match", "copywriting"} and self.work_id is None:
            raise ValueError("该会话类型必须提供 work_id")
        if self.session_type == "chat" and self.message is None:
            raise ValueError("通用对话必须提供 message")
        return self


class AgentSessionTitleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=60)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if not 1 <= len(cleaned) <= 60:
            raise ValueError("会话标题长度须为 1~60 字符")
        return cleaned


class AgentMessageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    expected_phase: str | None = None

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        return _clean_message(value)


class AgentConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "modify", "reject"]
    expected_phase: Literal["confirming", "reviewing"]
    modifications: dict[str, Any] | None = None
    needs_copywriting: bool | None = None

    @model_validator(mode="after")
    def validate_action_fields(self) -> AgentConfirmRequest:
        if self.action == "modify" and self.modifications is None:
            raise ValueError("modify 动作必须提供 modifications")
        if self.action in {"approve", "reject"} and self.modifications is not None:
            raise ValueError("approve 与 reject 动作的 modifications 必须为 null")
        return self


class AnalysisTaskCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_top_k: int = Field(default=3, ge=1, le=5)
    expected_status: Literal["draft", "analyzed"]
