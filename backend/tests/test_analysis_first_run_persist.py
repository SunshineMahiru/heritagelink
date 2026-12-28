"""回归测试：无历史 work_analysis 行的新作品首次分析必须成功生成非降级报告。"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from types import SimpleNamespace

from app.agent.handlers import AgentToolHandlers
from app.agent.runtime import AgentRuntime
from app.agent.tools import ToolRegistry
from app.llm.gateway import LLMResult
from app.services.agent import AgentSessionRecord
from app.services.works import WorkRecord


class _FakeStore:
    def __init__(self, work: WorkRecord, session: AgentSessionRecord) -> None:
        self.work = work
        self.session = session
        self.analysis = None
        self.tool_calls: list[dict] = []
        self.saves = 0

    async def get_session(self, session_id: int):
        return self.session

    async def update_session(self, session_id: int, updates: dict, *, now=None):
        for key, value in updates.items():
            setattr(self.session, key, value)
        return self.session

    async def save_checkpoint(self, session_id: int, state: dict) -> None:
        return None

    async def get_work(self, work_id: int):
        return self.work

    async def transition_work_status(self, *, work_id: int, expected_status: str, new_status: str):
        if self.work.status == expected_status:
            self.work.status = new_status
        return True

    async def get_work_analysis(self, work_id: int):
        return self.analysis

    async def save_work_analysis(self, record):
        self.saves += 1
        self.analysis = dataclasses.replace(record, id=1)
        return self.analysis

    async def add_tool_call(self, **kwargs):
        self.tool_calls.append(kwargs)
        idx = len(self.tool_calls)
        return SimpleNamespace(
            id=idx,
            tool_input=kwargs.get("tool_input"),
            tool_output=kwargs.get("tool_output"),
        )

    async def add_message(self, **kwargs):
        return SimpleNamespace(id=1)

    async def images_for_work(self, work_id: int):
        return [SimpleNamespace(id=1, original_url="https://example.com/work.jpg", is_primary=True, sha256="a" * 64)]


class _FakeInference:
    async def predict(self, *, work_id, images, vl_image_limit=1):
        return SimpleNamespace(
            degraded=False,
            degradation_reasons=[],
            grad_cam_urls=["/api/v1/files/derived/gradcam/test-0.png"],
            grad_cam_images=[],
            analysis_version="analysis-v1",
            craft_type="ceramic",
            craft_confidence=0.99,
            sub_type="blue_and_white",
            sub_confidence=0.97,
            style_tags=[{"code": "traditional_pattern", "confidence": 0.95}],
            style_vector=None,
            style_embedding_model=None,
            style_embedding_version=None,
            complexity_score=68.0,
            complexity_components={},
            model_versions={"image_model": "efficientnet_b0_se-v5"},
            style_description="青花发色沉稳，缠枝莲纹层次清晰",
            visible_details=["缠枝莲纹", "青花分水"],
            quality_score=88.0,
            inference_time=1.2,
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
                    "source": "公开馆藏资料",
                }
            ],
            "degraded": False,
        }


class _FakeLLM:
    async def chat_text(self, messages, **kwargs):
        payload = {
            "suggestions": [
                {
                    "category": "技法",
                    "priority": "medium",
                    "title": "强化青花分水浓淡层次",
                    "detail": "参考传统分水技法控制料水浓度，丰富花瓣明暗过渡。",
                    "reference": {"doc_id": 7, "chunk_id": 71, "title": "青花分水技法", "source": "公开馆藏资料"},
                }
            ]
        }
        return LLMResult(
            content=json.dumps(payload, ensure_ascii=False),
            model="qwen-plus",
            finish_reason="stop",
            usage={"prompt_tokens": 300, "completion_tokens": 120, "total_tokens": 420},
            estimated_cost=0.001,
            provider="bailian",
            price_version="bailian-v1",
        )


def test_first_time_analysis_without_existing_row_succeeds() -> None:
    work = WorkRecord(
        id=41,
        inheritor_id=1,
        inheritor_user_id=1,
        title="新作品首次分析青花瓶",
        craft_type="ceramic",
        sub_type="blue_and_white",
        status="analyzing",
    )
    session = AgentSessionRecord(
        id=501,
        user_id=1,
        work_id=41,
        session_type="analysis",
        status="active",
        phase="queued",
        context={"task_id": 9001, "previous_work_status": "draft", "knowledge_top_k": 3},
    )
    store = _FakeStore(work, session)

    works_port = SimpleNamespace(
        get_work=store.get_work,
        images_for_work=store.images_for_work,
    )
    handlers = AgentToolHandlers(
        works=works_port,
        market=SimpleNamespace(),
        knowledge=_FakeKnowledge(),
        inference=_FakeInference(),
        llm=_FakeLLM(),
        agent_data=store,
        publish_data=SimpleNamespace(),
        publish=None,
    )
    registry = ToolRegistry.with_default_contracts()
    handlers.register(registry)
    runtime = AgentRuntime(
        store,
        registry,
        None,
        publish_store=None,
        market_service=None,
        handlers=handlers,
    )

    result = asyncio.run(runtime.run(session.id))

    assert result is not None
    assert (
        result["status"] == "completed"
    ), f"expected completed, got {result.get('status')} error={result.get('error')}"
    assert work.status == "analyzed"
    assert store.analysis is not None
    assert store.analysis.suggestions and len(store.analysis.suggestions) >= 1
    assert store.analysis.model_version != "analysis-pending"
    assert "qwen-plus" in store.analysis.model_version
    assert store.saves == 2  # 首次占位写入 1 次，正式分析记录 upsert 覆盖 1 次
