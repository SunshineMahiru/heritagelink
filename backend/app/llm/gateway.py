"""大模型网关（P3-32 骨架）。

职责：
- 所有供应商统一走 OpenAI 兼容 ``/chat/completions``，切换模型/供应商只改配置，业务代码不感知；
- 主模型按退避重试耗尽后自动切到备用模型（``used_fallback=True``），并对限流/拥塞返回码做重试；
- 厂商特有参数（如智谱 ``thinking: {"type": "disabled"}``）由 ``LLM_THINKING_DISABLED`` 开关控制，不写死在调用方；
- 提供 ``parse_json_content`` 统一剥离代码围栏与单键外层包裹
  （智谱 ``response_format=json_object`` 实测会输出 ``{"answer": {...}}``）。

本模块为骨架：三级预算熔断与调用量统计在后续与 P3-31/监控指标一并接入。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

# 可重试的 HTTP 状态与智谱限流/并发类错误码（1305=访问量过大）。
RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
RETRYABLE_ERROR_CODES = frozenset({"1302", "1303", "1304", "1305", "1113"})
_BACKOFF_SECONDS: tuple[float, ...] = (1.0, 3.0, 6.0)
_FENCE_PATTERN = re.compile(r"^```[a-zA-Z0-9_-]*\s*\n(?P<body>.*?)\n?```\s*$", re.DOTALL)
_JSON_PATTERN = re.compile(r"(\{.*\}|\[.*\])", re.DOTALL)
# 仅对已知的外层包装键剥离一层，避免误拆业务对象自身的单字段（如 {"dimensions": [...]}）。
JSON_WRAPPER_KEYS = frozenset({"answer", "result", "data", "output", "response"})


@dataclass(frozen=True)
class LLMResult:
    """一次成功的大模型调用结果（字段可直接写入分析结果与日志）。"""

    content: str
    model: str
    finish_reason: str | None
    usage: dict[str, int] = field(default_factory=dict)
    attempts: int = 1
    used_fallback: bool = False
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: int = 0
    provider: str | None = None
    estimated_cost: float = 0.0
    price_version: str | None = None

    def trace_fields(self) -> dict[str, Any]:
        """供日志/追踪使用的字段，不包含提示词与正文。"""

        return {
            "llm_provider": self.provider,
            "llm_model": self.model,
            "llm_finish_reason": self.finish_reason,
            "llm_attempts": self.attempts,
            "llm_used_fallback": self.used_fallback,
            "llm_latency_ms": self.latency_ms,
            "llm_usage": dict(self.usage),
        }


class LLMGatewayError(RuntimeError):
    """网关配置错误或所有候选模型均调用失败。"""

    def __init__(
        self,
        message: str,
        *,
        attempts: int = 0,
        last_status: int | None = None,
        last_error: Any = None,
    ) -> None:
        super().__init__(message)
        self.attempts = attempts
        self.last_status = last_status
        self.last_error = last_error


def strip_code_fence(text: str) -> str:
    """去掉模型输出中的 Markdown 代码围栏。"""

    stripped = text.strip()
    matched = _FENCE_PATTERN.match(stripped)
    return matched.group("body").strip() if matched else stripped


def parse_json_content(text: str) -> dict[str, Any] | list[Any]:
    """解析模型返回的 JSON：剥离代码围栏、提取对象片段并去掉单键外层包裹。"""

    if not text or not text.strip():
        raise ValueError("模型返回内容为空，无法解析 JSON")
    cleaned = strip_code_fence(text)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        matched = _JSON_PATTERN.search(cleaned)
        if not matched:
            raise
        data = json.loads(matched.group(1))
    # 单键外层包裹（如 {"answer": {...}} 或 {"result": [...]}）剥离一层；仅限已知包装键。
    if isinstance(data, dict) and len(data) == 1:
        only_key, only_value = next(iter(data.items()))
        if only_key.lower() in JSON_WRAPPER_KEYS and isinstance(only_value, (dict, list)):
            data = only_value
    if not isinstance(data, (dict, list)):
        raise ValueError("模型返回的 JSON 顶层必须是对象或数组")
    return data


class LLMGateway:
    """OpenAI 兼容大模型网关（async）。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        text_models: Sequence[str],
        vl_models: Sequence[str] = (),
        timeout_seconds: float = 30.0,
        max_attempts: int = 3,
        thinking_disabled: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if not base_url or not api_key:
            raise LLMGatewayError("缺少 LLM_BASE_URL 或 LLM_API_KEY，无法初始化大模型网关")
        if max_attempts < 1:
            raise LLMGatewayError("LLM_MAX_ATTEMPTS 必须大于等于 1")
        self._text_models = tuple(dict.fromkeys(m for m in text_models if m))
        if not self._text_models:
            raise LLMGatewayError("至少需要配置一个文本模型（LLM_TEXT_MODEL）")
        self._vl_models = tuple(dict.fromkeys(m for m in vl_models if m))
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._max_attempts = max_attempts
        self._thinking_disabled = thinking_disabled
        self._transport = transport
        self._sleep = sleep or asyncio.sleep

    @property
    def text_models(self) -> tuple[str, ...]:
        return self._text_models

    @property
    def vl_models(self) -> tuple[str, ...]:
        return self._vl_models

    async def chat_text(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        response_format: Mapping[str, Any] | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> LLMResult:
        """文本调用（多轮消息 / 工具调用 / JSON 输出）。"""

        payload: dict[str, Any] = {
            "messages": [dict(message) for message in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            payload["response_format"] = dict(response_format)
        if tools:
            payload["tools"] = [dict(tool) for tool in tools]
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
        return await self._chat(payload, self._text_models)

    async def chat_vision(
        self,
        prompt: str,
        image_url: str,
        *,
        temperature: float = 0.1,
        max_tokens: int = 800,
    ) -> LLMResult:
        """单张图片的视觉理解调用（图片以 URL 或 data URL 传入）。"""

        if not self._vl_models:
            raise LLMGatewayError("未配置视觉模型（LLM_VL_MODEL），无法调用视觉理解")
        payload: dict[str, Any] = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": image_url}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        return await self._chat(payload, self._vl_models)

    async def _chat(
        self,
        payload: Mapping[str, Any],
        models: Sequence[str],
    ) -> LLMResult:
        attempts = 0
        last_status: int | None = None
        last_error: Any = None
        for index, model in enumerate(models):
            used_fallback = index > 0
            for attempt in range(self._max_attempts):
                attempts += 1
                body = dict(payload)
                body["model"] = model
                if self._thinking_disabled:
                    # 厂商特有参数：仅当 LLM_THINKING_DISABLED=true 时发送（智谱 GLM 专用）。
                    body["thinking"] = {"type": "disabled"}
                started = time.perf_counter()
                try:
                    status, data = await self._request(body)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_status, last_error = None, type(exc).__name__
                    if attempt < self._max_attempts - 1:
                        await self._sleep(self._backoff(attempt))
                        continue
                    break
                latency_ms = int((time.perf_counter() - started) * 1000)
                if status == 200 and isinstance(data, dict) and "error" not in data:
                    return self._to_result(data, model, attempts, used_fallback, latency_ms)
                error = data.get("error") if isinstance(data, dict) else None
                code = str(error.get("code")) if isinstance(error, dict) else ""
                last_status = status
                last_error = error if error is not None else status
                retryable = status in RETRYABLE_STATUS or code in RETRYABLE_ERROR_CODES
                if not retryable:
                    raise LLMGatewayError(
                        f"大模型返回不可重试错误：HTTP {status}",
                        attempts=attempts,
                        last_status=status,
                        last_error=last_error,
                    )
                if attempt < self._max_attempts - 1:
                    await self._sleep(self._backoff(attempt))
        raise LLMGatewayError(
            f"大模型调用失败：候选模型 {tuple(models)} 共尝试 {attempts} 次",
            attempts=attempts,
            last_status=last_status,
            last_error=last_error,
        )

    async def _request(self, body: Mapping[str, Any]) -> tuple[int, Any]:
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(
            timeout=self._timeout_seconds,
            transport=self._transport,
        ) as client:
            response = await client.post(url, headers=headers, json=dict(body))
        try:
            data: Any = response.json()
        except ValueError:
            data = {"_raw": response.text[:500]}
        return response.status_code, data

    @staticmethod
    def _backoff(attempt_index: int) -> float:
        return _BACKOFF_SECONDS[min(attempt_index, len(_BACKOFF_SECONDS) - 1)]

    def _to_result(
        self,
        data: Mapping[str, Any],
        requested_model: str,
        attempts: int,
        used_fallback: bool,
        latency_ms: int,
    ) -> LLMResult:
        choices = data.get("choices") or []
        choice = choices[0] if choices else {}
        message = choice.get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            content = "" if content is None else str(content)
        raw_usage = data.get("usage") or {}
        usage = {key: int(value) for key, value in raw_usage.items() if isinstance(value, (int, float))}
        tool_calls = [dict(item) for item in (message.get("tool_calls") or []) if isinstance(item, dict)]
        return LLMResult(
            content=content,
            model=str(data.get("model") or requested_model),
            finish_reason=choice.get("finish_reason"),
            usage=usage,
            attempts=attempts,
            used_fallback=used_fallback,
            tool_calls=tool_calls,
            latency_ms=latency_ms,
        )


def build_gateway_from_settings(settings: Any) -> LLMGateway:
    """按应用配置构建设置好的网关实例（从环境变量 /.env 读取）。"""

    return LLMGateway(
        base_url=settings.llm_base_url or "",
        api_key=settings.llm_api_key or "",
        text_models=(settings.llm_text_model or "", settings.llm_text_fallback or ""),
        vl_models=(settings.llm_vl_model or "", settings.llm_vl_fallback or ""),
        timeout_seconds=settings.llm_timeout_seconds,
        max_attempts=settings.llm_max_attempts,
        thinking_disabled=settings.llm_thinking_disabled,
    )
