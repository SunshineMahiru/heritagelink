"""工具调用成本与 token 台账测试：成功、重试失败与异常路径均保留已耗用量。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agent.handlers import AgentToolHandlers
from app.agent.runtime import AgentRuntime
from app.agent.tools import ToolContext, ToolError, ToolRegistry
from app.agent.usage import ToolUsage
from app.llm.gateway import LLMResult
from app.services.agent import AgentSessionRecord
from app.services.works import WorkRecord


class _FakeStore:
    def __init__(self) -> None:
        self.tool_calls: list[dict] = []

    async def add_tool_call(self, **kwargs):
        kwargs["id"] = len(self.tool_calls) + 1
        self.tool_calls.append(kwargs)
        return SimpleNamespace(id=kwargs["id"])


class _FakeLLM:
    def __init__(self, responses: list[LLMResult]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    async def chat_text(self, messages, **kwargs):
        self.calls.append("text")
        return self._responses.pop(0)

    async def chat_vision(self, prompt, image_url, **kwargs):
        self.calls.append("vision")
        return self._responses.pop(0)


class _FakeInference:
    def __init__(self) -> None:
        self.calls: list[int] = []

    async def predict(self, *, work_id, images, vl_image_limit=1):
        self.calls.append(work_id)
        return SimpleNamespace(
            degraded=False,
            degradation_reasons=[],
            grad_cam_urls=[],
            grad_cam_images=[],
            style_description=None,
            visible_details=[],
            quality_score=None,
            analysis_version="analysis-v1",
            craft_type="ceramic",
            craft_confidence=0.91,
            sub_type="blue_and_white",
            sub_confidence=0.88,
            style_tags=[],
            style_vector=None,
            style_embedding_model=None,
            style_embedding_version=None,
            complexity_score=42.0,
            complexity_components={},
            model_versions={"classifier": "efficientnet_b0_se-v4"},
            inference_time=0.25,
        )


class _FakeKnowledge:
    async def search(self, principal, **kwargs):
        return {
            "items": [
                {
                    "doc_id": 7,
                    "chunk_id": 71,
                    "title": "青花分水技法",
                    "snippet": "分水技法通过浓淡层次表现纹样。",
                    "source": "公开资料",
                }
            ],
            "degraded": False,
        }


def _vl_json() -> str:
    review = {
        name: {"score": 4, "reason": "可见工艺细节"}
        for name in ("craftsmanship", "design", "material", "technique", "innovation")
    }
    return json.dumps(
        {
            "style_description": "青花分水层次清晰",
            "visible_details": ["青花纹样", "分水层次"],
            "quality_score": 82,
            "vl_review": review,
        },
        ensure_ascii=False,
    )


def _handlers(llm: _FakeLLM, *, analysis=None, image_url: str = "https://example.com/work.jpg") -> AgentToolHandlers:
    works = SimpleNamespace(
        get_work=lambda _work_id: _async_return(
            WorkRecord(
                id=1,
                inheritor_id=1,
                inheritor_user_id=2,
                title="青花瓷瓶",
                craft_type="ceramic",
                sub_type="blue_and_white",
                status="analyzed",
            )
        ),
        images_for_work=lambda _work_id: _async_return(
            [SimpleNamespace(id=1, original_url=image_url, is_primary=True, sha256="a" * 64)]
        ),
    )
    agent_data = SimpleNamespace(get_work_analysis=lambda _work_id: _async_return(analysis))
    return AgentToolHandlers(
        works=works,
        market=SimpleNamespace(),
        knowledge=_FakeKnowledge(),
        inference=_FakeInference(),
        llm=llm,
        agent_data=agent_data,
        publish_data=SimpleNamespace(),
        publish=None,
    )


async def _async_return(value):
    return value


def test_tool_usage_ledger_accumulates_multiple_calls() -> None:
    usage = ToolUsage()
    usage.record(
        LLMResult(
            content="a",
            model="qwen-plus",
            finish_reason="stop",
            usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            estimated_cost=0.00025,
            provider="bailian",
            price_version="bailian-v1",
        ),
        kind="text",
    )
    usage.record(
        LLMResult(
            content="b",
            model="qwen3-vl-plus",
            finish_reason="stop",
            usage={"prompt_tokens": 30, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 12}},
            estimated_cost=0.000125,
            provider="bailian",
            price_version="bailian-v1",
        ),
        kind="vision",
    )
    assert usage.tokens == 160
    assert usage.cost_value == pytest.approx(0.000375)
    detail = usage.detail()
    assert detail is not None
    assert detail["prompt_tokens"] == 130
    assert detail["cached_input_tokens"] == 12
    assert detail["completion_tokens"] == 30
    assert detail["total_tokens"] == 160
    assert detail["estimated_cost"] == pytest.approx(0.000375)
    assert [item["modality"] for item in detail["calls"]] == ["text", "vision"]
    assert detail["calls"][1]["model"] == "qwen3-vl-plus"


def test_analyze_work_image_records_real_vl_model_tokens_and_cost() -> None:
    llm = _FakeLLM(
        [
            LLMResult(
                content=_vl_json(),
                model="qwen3-vl-plus",
                finish_reason="stop",
                usage={"prompt_tokens": 400, "completion_tokens": 120, "total_tokens": 520},
                estimated_cost=0.0021,
                provider="bailian",
                price_version="bailian-v1",
            )
        ]
    )
    handlers = _handlers(llm)
    usage = ToolUsage()
    context = ToolContext(user_id=2, role="inheritor", session_id=5, usage=usage)

    result = asyncio.run(handlers.analyze_work_image(context, {"work_id": 1}))

    assert result["vl_review"]["is_degraded"] is False
    assert result["model_versions"]["vl"] == "qwen3-vl-plus"
    assert result["token_usage"] == 520
    assert usage.tokens == 520
    assert usage.cost_value == pytest.approx(0.0021)
    detail = usage.detail()
    assert detail is not None and detail["calls"][0]["model"] == "qwen3-vl-plus"


def test_analyze_work_image_keeps_usage_when_vl_output_invalid() -> None:
    llm = _FakeLLM(
        [
            LLMResult(
                content="not-json",
                model="qwen3-vl-plus",
                finish_reason="stop",
                usage={"prompt_tokens": 300, "completion_tokens": 20, "total_tokens": 320},
                estimated_cost=0.0013,
                provider="bailian",
                price_version="bailian-v1",
            )
        ]
    )
    usage = ToolUsage()
    context = ToolContext(user_id=2, role="inheritor", session_id=5, usage=usage)

    result = asyncio.run(_handlers(llm).analyze_work_image(context, {"work_id": 1}))

    assert result["degraded"] is True
    assert "VL_UNAVAILABLE" in result["degradation_reasons"]
    assert result["token_usage"] == 320
    assert usage.tokens == 320
    assert usage.cost_value == pytest.approx(0.0013)


def test_generate_suggestions_retry_counts_both_calls() -> None:
    valid = json.dumps(
        {
            "suggestions": [
                {
                    "category": "技法",
                    "priority": "high",
                    "title": "突出分水层次",
                    "detail": "参考知识片段中的分水技法，在说明中强调浓淡层次。",
                    "reference": {"doc_id": 7, "chunk_id": 71, "title": "青花分水技法", "source": "公开资料"},
                }
            ]
        },
        ensure_ascii=False,
    )
    llm = _FakeLLM(
        [
            LLMResult(
                content="not-json",
                model="qwen-plus",
                finish_reason="stop",
                usage={"prompt_tokens": 600, "completion_tokens": 100, "total_tokens": 700},
                estimated_cost=0.003,
                provider="bailian",
                price_version="bailian-v1",
            ),
            LLMResult(
                content=valid,
                model="qwen-plus",
                finish_reason="stop",
                usage={"prompt_tokens": 620, "completion_tokens": 120, "total_tokens": 740},
                estimated_cost=0.0033,
                provider="bailian",
                price_version="bailian-v1",
            ),
        ]
    )
    analysis = SimpleNamespace(
        id=9,
        analysis_version="analysis-v1",
        craft_type_pred="ceramic",
        sub_type_pred="blue_and_white",
        craft_confidence=0.91,
        sub_confidence=0.88,
        style_tags=[],
        style_description=None,
        visible_details=[],
        complexity_score=42.0,
        suggestions=[],
    )
    usage = ToolUsage()
    context = ToolContext(user_id=2, role="inheritor", session_id=5, usage=usage)

    result = asyncio.run(_handlers(llm, analysis=analysis).generate_suggestions(context, {"work_id": 1}))

    assert result["degraded"] is False
    assert result["model_version"] == "qwen-plus"
    assert len(result["suggestions"]) == 1
    assert llm.calls == ["text", "text"]
    assert usage.tokens == 1440
    assert usage.cost_value == pytest.approx(0.0063)
    assert result["token_usage"] == 1440
    detail = usage.detail()
    assert detail is not None and len(detail["calls"]) == 2


def _runtime(store: _FakeStore) -> AgentRuntime:
    registry = ToolRegistry.with_default_contracts()

    async def detail_handler(context: ToolContext, arguments: dict):
        assert context.usage is not None
        context.usage.record(
            LLMResult(
                content="ok",
                model="qwen-plus",
                finish_reason="stop",
                usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                estimated_cost=0.001234,
                provider="bailian",
                price_version="bailian-v1",
            )
        )
        return {"work_id": arguments["work_id"], "token_usage": 999}

    registry.register_handler("get_work_detail", detail_handler)
    return AgentRuntime(store, registry, None, publish_store=None, market_service=None)


def _session() -> AgentSessionRecord:
    return AgentSessionRecord(id=3, user_id=2, work_id=1, session_type="analysis", context={})


def test_runtime_persists_real_cost_and_token_detail() -> None:
    store = _FakeStore()
    runtime = _runtime(store)
    state = {"session_id": 3, "token_usage": 0}

    output = asyncio.run(runtime._run_tool(_session(), state, "get_work_detail", {"work_id": 1}))

    assert output["token_usage"] == 999  # 处理器返回的旧字段不影响账本口径
    assert state["token_usage"] == 150
    assert len(store.tool_calls) == 1
    call = store.tool_calls[0]
    assert call["tokens_used"] == 150
    assert call["estimated_cost"] == pytest.approx(0.001234)
    assert call["status"] == "success"
    detail = call["tool_output"]["llm_usage"]
    assert detail["prompt_tokens"] == 100
    assert detail["completion_tokens"] == 50
    assert detail["estimated_cost"] == pytest.approx(0.001234)
    assert detail["calls"][0]["model"] == "qwen-plus"


def test_runtime_preserves_usage_when_tool_fails_after_llm_call() -> None:
    store = _FakeStore()
    runtime = _runtime(store)
    registry = runtime._registry

    async def failing_handler(context: ToolContext, arguments: dict):
        assert context.usage is not None
        context.usage.record(
            LLMResult(
                content="partial",
                model="qwen-plus",
                finish_reason="stop",
                usage={"prompt_tokens": 200, "completion_tokens": 30, "total_tokens": 230},
                estimated_cost=0.0015,
                provider="bailian",
                price_version="bailian-v1",
            )
        )
        raise ToolError("BUDGET_EXCEEDED", "会话预算已达上限", retryable=False)

    registry.register_handler("get_work_detail", failing_handler)
    state = {"session_id": 3, "token_usage": 10}

    with pytest.raises(ToolError):
        asyncio.run(runtime._run_tool(_session(), state, "get_work_detail", {"work_id": 1}))

    assert state["token_usage"] == 240
    call = store.tool_calls[0]
    assert call["status"] == "error"
    assert call["tokens_used"] == 230
    assert call["estimated_cost"] == pytest.approx(0.0015)
    detail = call["tool_output"]["llm_usage"]
    assert detail["total_tokens"] == 230
    assert detail["prompt_tokens"] == 200
    assert detail["completion_tokens"] == 30


def test_runtime_falls_back_to_output_tokens_without_ledger() -> None:
    store = _FakeStore()
    registry = ToolRegistry.with_default_contracts()

    async def plain_handler(context: ToolContext, arguments: dict):
        assert context.usage is not None and context.usage.has_calls is False
        return {"work_id": arguments["work_id"], "token_usage": 30}

    registry.register_handler("get_work_detail", plain_handler)
    runtime = AgentRuntime(store, registry, None, publish_store=None, market_service=None)
    state = {"session_id": 3, "token_usage": 0}

    asyncio.run(runtime._run_tool(_session(), state, "get_work_detail", {"work_id": 1}))

    assert state["token_usage"] == 30
    call = store.tool_calls[0]
    assert call["tokens_used"] == 30
    assert call["estimated_cost"] == 0.0
    # tool_output 摘要脱敏会移除 token 相关键，此处仅确认未注入 llm_usage 明细。
    assert call["tool_output"] == {"work_id": 1}
