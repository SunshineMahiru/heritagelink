"""大模型网关骨架测试（P3-32）：协议载荷、主备切换、重试与 JSON 解析。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.llm import LLMGateway, LLMGatewayError, build_gateway_from_settings, parse_json_content


def _ok(content: str = "完成", model: str = "primary-text", **extra) -> httpx.Response:
    message: dict = {"role": "assistant", "content": content}
    if extra.get("tool_calls"):
        message["tool_calls"] = extra["tool_calls"]
        message["content"] = None
    body = {
        "id": "req-1",
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": extra.get("finish_reason", "stop")}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }
    return httpx.Response(200, json=body)


def _err(status: int, code: str | None = None) -> httpx.Response:
    error = {"message": "boom"}
    if code:
        error["code"] = code
    return httpx.Response(status, json={"error": error})


async def _no_sleep(_: float) -> None:
    return None


def _make_gateway(handler, **overrides):
    recorded: list[dict] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        recorded.append(payload)
        return handler(payload)

    gateway = LLMGateway(
        base_url="https://llm.example/v1",
        api_key="test-key",
        text_models=("primary-text", "fallback-text"),
        vl_models=("primary-vl", "fallback-vl"),
        max_attempts=2,
        transport=httpx.MockTransport(wrapped),
        sleep=_no_sleep,
        **overrides,
    )
    return gateway, recorded


def _run(coro):
    return asyncio.run(coro)


def test_text_call_success_sends_payload_and_thinking_flag() -> None:
    gateway, recorded = _make_gateway(lambda payload: _ok("景德镇青花瓷", model="primary-text"))

    result = _run(gateway.chat_text([{"role": "user", "content": "介绍青花瓷"}], max_tokens=64))

    assert result.content == "景德镇青花瓷"
    assert result.model == "primary-text"
    assert result.usage == {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}
    assert result.attempts == 1
    assert result.used_fallback is False
    sent = recorded[0]
    assert sent["model"] == "primary-text"
    assert sent["max_tokens"] == 64
    assert sent["messages"] == [{"role": "user", "content": "介绍青花瓷"}]
    assert sent["thinking"] == {"type": "disabled"}
    trace = result.trace_fields()
    assert trace["llm_model"] == "primary-text"
    assert "content" not in trace


def test_thinking_flag_can_be_disabled_for_other_providers() -> None:
    gateway, recorded = _make_gateway(lambda payload: _ok(), thinking_disabled=False)

    _run(gateway.chat_text([{"role": "user", "content": "hi"}]))

    assert "thinking" not in recorded[0]


def test_tools_and_response_format_are_forwarded() -> None:
    gateway, recorded = _make_gateway(lambda payload: _ok())
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]

    _run(
        gateway.chat_text(
            [{"role": "user", "content": "查知识库"}],
            response_format={"type": "json_object"},
            tools=tools,
            tool_choice="auto",
        )
    )

    assert recorded[0]["response_format"] == {"type": "json_object"}
    assert recorded[0]["tools"] == tools
    assert recorded[0]["tool_choice"] == "auto"


def test_tool_calls_in_response_are_extracted() -> None:
    calls = [{"id": "call-1", "type": "function", "function": {"name": "get_knowledge_snippet", "arguments": "{}"}}]
    gateway, _ = _make_gateway(lambda payload: _ok(tool_calls=calls, finish_reason="tool_calls"))

    result = _run(gateway.chat_text([{"role": "user", "content": "检索"}], tools=[{"type": "function"}]))

    assert result.finish_reason == "tool_calls"
    assert result.tool_calls == calls
    assert result.content == ""


def test_retry_primary_then_fallback_on_rate_limit() -> None:
    def handler(payload):
        if payload["model"] == "primary-text":
            return _err(429, "1305")
        return _ok("兜底回答", model="fallback-text")

    gateway, recorded = _make_gateway(handler)

    result = _run(gateway.chat_text([{"role": "user", "content": "hi"}]))

    assert result.content == "兜底回答"
    assert result.model == "fallback-text"
    assert result.used_fallback is True
    assert result.attempts == 3
    assert [item["model"] for item in recorded] == ["primary-text", "primary-text", "fallback-text"]


def test_non_retryable_error_raises_without_fallback() -> None:
    gateway, recorded = _make_gateway(lambda payload: _err(401))

    with pytest.raises(LLMGatewayError) as exc_info:
        _run(gateway.chat_text([{"role": "user", "content": "hi"}]))

    assert exc_info.value.attempts == 1
    assert exc_info.value.last_status == 401
    assert [item["model"] for item in recorded] == ["primary-text"]


def test_all_models_exhausted_raises_with_attempt_count() -> None:
    gateway, recorded = _make_gateway(lambda payload: _err(503))

    with pytest.raises(LLMGatewayError) as exc_info:
        _run(gateway.chat_text([{"role": "user", "content": "hi"}]))

    assert exc_info.value.attempts == 4
    assert exc_info.value.last_status == 503
    assert len(recorded) == 4


def test_timeout_is_retried_and_then_falls_back() -> None:
    def handler(payload):
        if payload["model"] == "primary-text":
            raise httpx.ReadTimeout("timeout", request=None)
        return _ok("超时后兜底", model="fallback-text")

    gateway, recorded = _make_gateway(handler)

    result = _run(gateway.chat_text([{"role": "user", "content": "hi"}]))

    assert result.content == "超时后兜底"
    assert result.used_fallback is True
    assert result.attempts == 3
    assert [item["model"] for item in recorded] == ["primary-text", "primary-text", "fallback-text"]


def test_vision_call_builds_image_content() -> None:
    gateway, recorded = _make_gateway(lambda payload: _ok('{"dimensions": []}', model="primary-vl"))

    result = _run(gateway.chat_vision("评价这张图", "data:image/png;base64,AAAA"))

    assert result.model == "primary-vl"
    sent = recorded[0]
    assert sent["model"] == "primary-vl"
    content = sent["messages"][0]["content"]
    assert content[0] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    assert content[1] == {"type": "text", "text": "评价这张图"}


def test_vision_call_requires_vl_model() -> None:
    gateway = LLMGateway(
        base_url="https://llm.example/v1",
        api_key="test-key",
        text_models=("primary-text",),
        vl_models=(),
        transport=httpx.MockTransport(lambda request: _ok()),
    )

    with pytest.raises(LLMGatewayError, match="LLM_VL_MODEL"):
        _run(gateway.chat_vision("评价", "data:image/png;base64,AAAA"))


def test_init_requires_credentials_and_models() -> None:
    with pytest.raises(LLMGatewayError):
        LLMGateway(base_url="", api_key="k", text_models=("m",))
    with pytest.raises(LLMGatewayError):
        LLMGateway(base_url="https://llm.example/v1", api_key="", text_models=("m",))
    with pytest.raises(LLMGatewayError):
        LLMGateway(base_url="https://llm.example/v1", api_key="k", text_models=("",))
    with pytest.raises(LLMGatewayError):
        LLMGateway(base_url="https://llm.example/v1", api_key="k", text_models=("m",), max_attempts=0)


def test_parse_json_content_handles_fence_wrapper_and_errors() -> None:
    assert parse_json_content('```json\n{"answer": {"craft": "青花瓷"}}\n```') == {"craft": "青花瓷"}
    assert parse_json_content('{"answer": [{"score": 4}]}') == [{"score": 4}]
    assert parse_json_content('{"craft": "青花瓷", "confidence": 0.9}') == {"craft": "青花瓷", "confidence": 0.9}
    assert parse_json_content('说明文字 {"dimensions": []} 结束') == {"dimensions": []}
    with pytest.raises(ValueError):
        parse_json_content("   ")
    with pytest.raises(ValueError):
        parse_json_content("not json at all")
    with pytest.raises(ValueError):
        parse_json_content('"just a string"')


def test_build_gateway_from_settings_reads_model_chains() -> None:
    settings = SimpleNamespace(
        llm_base_url="https://llm.example/v1",
        llm_api_key="test-key",
        llm_text_model="glm-4-flash-250414",
        llm_text_fallback="glm-4.7-flash",
        llm_vl_model="glm-4v-flash",
        llm_vl_fallback="glm-4.6v-flash",
        llm_timeout_seconds=45.0,
        llm_max_attempts=4,
        llm_thinking_disabled=True,
    )

    gateway = build_gateway_from_settings(settings)

    assert gateway.text_models == ("glm-4-flash-250414", "glm-4.7-flash")
    assert gateway.vl_models == ("glm-4v-flash", "glm-4.6v-flash")
