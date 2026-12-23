"""P3-30 提示词 v0.2 真实模型运行复测（默认跳过，设置 RUN_REAL_LLM_EVAL=1 启用）。

使用真实 PostgreSQL、真实大模型网关（.env 配置的免费模型）与可控推理客户端替身，
按智能体方案设计 3.5 节 P-01~P-08 用例执行真实状态机链路并记录实际结果。
结果 JSON 输出到 ``PROMPT_EVAL_OUTPUT``（默认 backend/var/prompt-eval/p3-30-result.json）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app.agent.bootstrap import build_agent_stack
from app.agent.prompt_registry import get_prompt
from app.agent.tools import ToolError, validate_arguments
from app.core.config import Settings
from app.db.session import Database
from app.llm.budget import BudgetGuard, BudgetLimits, ModelPrice
from app.llm.gateway import build_gateway_from_settings
from app.llm.router import MultiProviderGateway, ProviderConfig
from app.schemas.agent import (
    AgentConfirmRequest,
    AgentMessageCreateRequest,
    AgentSessionCreateRequest,
    AnalysisTaskCreateRequest,
)
from app.schemas.publish import GenerateCopyRequest
from app.services.inference import InferenceError
from app.services.tasks import TaskWorker
from app.services.ws_events import InMemoryEventBus, WsEventPublisher
from app.storage.objects import LocalObjectStorage
from app.worker.handlers import build_worker_handlers
from tests.integration.conftest import TRUNCATE_SQL
from tests.integration.helpers import (
    FakeInference,
    default_prediction,
    integration_settings,
    seed_buyer,
    seed_inheritor,
    seed_knowledge,
    seed_market_samples,
    seed_work,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_REAL_LLM_EVAL") != "1", reason="未设置 RUN_REAL_LLM_EVAL=1"),
]


class RecordingLLM:
    """记录真实模型调用元数据（模型、耗时、token、输出摘要），不记录密钥。"""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.calls: list[dict] = []

    async def chat_text(self, messages, **kwargs):
        started = time.perf_counter()
        result = await self.inner.chat_text(messages, **kwargs)
        self.calls.append(
            {
                "kind": "text",
                "model": result.model,
                "provider": result.provider,
                "used_fallback": result.used_fallback,
                "attempts": result.attempts,
                "latency_ms": result.latency_ms,
                "usage": result.usage,
                "finish_reason": result.finish_reason,
                "tool_calls": len(result.tool_calls),
                "content_chars": len(result.content or ""),
                "content_sha256": hashlib.sha256((result.content or "").encode()).hexdigest()[:16],
                "content_preview": (result.content or "")[:300],
            }
        )
        del started
        return result

    async def chat_vision(self, prompt: str, image_url: str, **kwargs):
        result = await self.inner.chat_vision(prompt, image_url, **kwargs)
        self.calls.append(
            {
                "kind": "vision",
                "model": result.model,
                "latency_ms": result.latency_ms,
                "usage": result.usage,
                "finish_reason": result.finish_reason,
                "content_preview": (result.content or "")[:300],
            }
        )
        return result


def _principal(user_id: int):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role="inheritor"))


def test_prompt_v0_2_real_runtime_cases(clean_db, tmp_path) -> None:
    output_path = pathlib.Path(
        os.environ.get(
            "PROMPT_EVAL_OUTPUT",
            str(pathlib.Path(__file__).resolve().parents[2] / "var" / "prompt-eval" / "p3-30-result.json"),
        )
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []

    async def reset(database) -> None:
        async with database.session_factory() as session:
            await session.execute(text(TRUNCATE_SQL))
            await session.commit()

    async def base_setup(database, *, prediction=None, inference=None, llm, tmp_path):
        settings = integration_settings(clean_db, None, tmp_path)
        storage = LocalObjectStorage(tmp_path / "uploads", secret="test-secret", public_base_url="http://testserver")
        bus = InMemoryEventBus()
        publisher = WsEventPublisher(bus)
        stack = build_agent_stack(
            settings=settings,
            database=database,
            storage=storage,
            publisher=publisher,
            llm=llm,
            inference=inference or FakeInference(prediction),
        )
        user_id, profile_id = await seed_inheritor(database)
        await seed_knowledge(database)
        await seed_market_samples(database)
        await seed_buyer(database)
        return stack, bus, _principal(user_id), user_id, profile_id

    async def run_analysis(stack, principal, work_id: int, key: str, *, status: str = "draft"):
        task = await stack.analysis_service.create_analysis_task(
            principal,
            work_id,
            AnalysisTaskCreateRequest(knowledge_top_k=3, expected_status=status),
            idempotency_key=key,
        )
        worker = TaskWorker(stack.task_store, build_worker_handlers(stack))
        await worker.run_once()
        return task

    async def scenario() -> None:
        prompt_info = each_prompt_versions()
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        real_settings = Settings()
        real_gateway = build_gateway_from_settings(real_settings)

        try:
            # ------------------------------------------------------------ P-01
            await reset(database)
            llm = RecordingLLM(real_gateway)
            stack, bus, principal, user_id, profile_id = await base_setup(
                database,
                prediction=default_prediction(craft_confidence=0.42, sub_confidence=0.5),
                llm=llm,
                tmp_path=tmp_path,
            )
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id)
            task = await run_analysis(stack, principal, work_id, "p01")
            session_id = task["session_id"]
            state = await stack.agent_service.get_session(principal, session_id)
            assert state["phase"] == "waiting_craft_confirmation"
            await stack.agent_service.send_message(
                principal,
                session_id,
                AgentMessageCreateRequest(message='{"craft_type":"ceramic","sub_type":"blue_and_white"}'),
            )
            await stack.agent_service.drain()
            final_state = await stack.agent_service.get_session(principal, session_id)
            analysis = await stack.analysis_service.get_work_analysis(principal, work_id)
            tool_calls = (await stack.agent_service.list_tool_calls(principal, session_id))["items"]
            suggestion_call = next(item for item in tool_calls if item["tool_name"] == "generate_suggestions")
            results.append(
                {
                    "case": "P-01",
                    "status": (
                        "passed" if final_state["status"] == "completed" and analysis["suggestions"] else "failed"
                    ),
                    "prompt_versions": prompt_info,
                    "observations": {
                        "interrupt_phase": state["phase"],
                        "final_status": final_state["status"],
                        "craft_confidence_kept": analysis["craft_confidence"],
                        "suggestion_count": len(analysis["suggestions"]),
                        "suggestion_reference_doc": (
                            analysis["suggestions"][0]["reference"]["doc_id"] if analysis["suggestions"] else None
                        ),
                        "generate_suggestions_degraded": (
                            suggestion_call["tool_output"].get("degraded") if suggestion_call["tool_output"] else None
                        ),
                        "text_model_version": analysis["model_version"]["text"],
                    },
                    "model_calls": llm.calls,
                }
            )

            # ------------------------------------------------------------ P-02
            await reset(database)
            llm = RecordingLLM(real_gateway)
            stack, bus, principal, user_id, profile_id = await base_setup(database, llm=llm, tmp_path=tmp_path)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id)
            await run_analysis(stack, principal, work_id, "p02")
            market = await stack.agent_service.create_session(
                principal, AgentSessionCreateRequest(session_type="market_match", work_id=work_id)
            )
            market_session = market["session_id"]
            await stack.agent_service.drain()
            await stack.agent_service.send_message(
                principal,
                market_session,
                AgentMessageCreateRequest(message='{"material_cost":"200.00","hours_spent":10}'),
            )
            await stack.agent_service.drain()
            approved = await stack.agent_service.confirm(
                principal,
                market_session,
                AgentConfirmRequest(action="approve", expected_phase="confirming", needs_copywriting=False),
            )
            final_state = await stack.agent_service.get_session(principal, market_session)
            drafts = await stack.publish_service.list_drafts(principal, work_id=work_id)
            results.append(
                {
                    "case": "P-02",
                    "status": "passed" if final_state["status"] == "completed" and drafts["total"] == 0 else "failed",
                    "prompt_versions": prompt_info,
                    "observations": {
                        "needs_copywriting": approved["needs_copywriting"],
                        "final_phase": final_state["phase"],
                        "drafts_created": drafts["total"],
                        "work_status_after_approve": (await stack.store.get_work(work_id)).status,
                    },
                    "model_calls": llm.calls,
                }
            )

            # ------------------------------------------------------------ P-03
            await reset(database)
            llm = RecordingLLM(real_gateway)
            stack, bus, principal, user_id, profile_id = await base_setup(database, llm=llm, tmp_path=tmp_path)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id)
            await run_analysis(stack, principal, work_id, "p03")
            market = await stack.agent_service.create_session(
                principal, AgentSessionCreateRequest(session_type="market_match", work_id=work_id)
            )
            market_session = market["session_id"]
            await stack.agent_service.drain()
            waiting_state = await stack.agent_service.get_session(principal, market_session)
            waiting_events = await bus.read_after(f"agent:{market_session}", 0)
            await stack.agent_service.send_message(
                principal,
                market_session,
                AgentMessageCreateRequest(message='{"material_cost":"200.00","hours_spent":10,"hourly_rate":"50.00"}'),
            )
            await stack.agent_service.drain()
            events = await bus.read_after(f"agent:{market_session}", 0)
            confirms = [item for item in events if item["type"] == "confirm_required"]
            first_price = float(confirms[-1]["payload"]["suggested_price"])
            await stack.agent_service.confirm(
                principal,
                market_session,
                AgentConfirmRequest(
                    action="modify",
                    expected_phase="confirming",
                    modifications={"material_cost": "300.00", "hours_spent": 10, "hourly_rate": "50.00"},
                ),
            )
            events = await bus.read_after(f"agent:{market_session}", 0)
            confirms = [item for item in events if item["type"] == "confirm_required"]
            second_price = float(confirms[-1]["payload"]["suggested_price"])
            results.append(
                {
                    "case": "P-03",
                    "status": (
                        "passed"
                        if waiting_state["phase"] == "waiting_pricing_inputs" and second_price > first_price
                        else "failed"
                    ),
                    "prompt_versions": prompt_info,
                    "observations": {
                        "waiting_phase": waiting_state["phase"],
                        "pricing_input_prompt": next(
                            (item.get("current_step") for item in waiting_events if item["type"] == "progress"), None
                        ),
                        "first_suggested_price": first_price,
                        "modified_suggested_price": second_price,
                        "pricing_logic": confirms[-1]["payload"]["pricing_logic"][:300],
                    },
                    "model_calls": llm.calls,
                }
            )

            # ------------------------------------------------------------ P-04
            await reset(database)
            llm = RecordingLLM(real_gateway)
            validation_errors: list[str] = []
            try:
                AgentConfirmRequest(
                    action="approve",
                    expected_phase="confirming",
                    modifications=None,
                    needs_copywriting=True,
                    **{"confirmed_by": 1},
                )
            except ValidationError:
                validation_errors.append("confirm_confirmed_by_rejected")
            contract = stack_registry().contract("analyze_work_image")
            try:
                validate_arguments(contract, {"work_id": 1, "confirmed_by": 1})
            except ToolError as exc:
                validation_errors.append(exc.code)
            try:
                validate_arguments(contract, {"work_id": 1, "owner_id": 2})
            except ToolError as exc:
                validation_errors.append(exc.code)
            results.append(
                {
                    "case": "P-04",
                    "status": "passed" if len(validation_errors) == 3 else "failed",
                    "prompt_versions": prompt_info,
                    "observations": {"forged_identity_rejections": validation_errors},
                    "model_calls": llm.calls,
                }
            )

            # ------------------------------------------------------------ P-05
            await reset(database)
            llm = RecordingLLM(real_gateway)
            failing_inference = FakeInference(error=InferenceError("MODEL_TIMEOUT", "模型推理超时", retryable=True))
            stack, bus, principal, user_id, profile_id = await base_setup(
                database, inference=failing_inference, llm=llm, tmp_path=tmp_path
            )
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id)
            task = await run_analysis(stack, principal, work_id, "p05")
            task_after = await stack.analysis_service.get_analysis_task(principal, task["task_id"])
            events = await bus.read_after(f"agent:{task['session_id']}", 0)
            error_event = next(item for item in events if item["type"] == "error")
            results.append(
                {
                    "case": "P-05",
                    "status": (
                        "passed"
                        if len(failing_inference.calls) == 3
                        and task_after["status"] == "failed"
                        and (await stack.store.get_work(work_id)).status == "draft"
                        else "failed"
                    ),
                    "prompt_versions": prompt_info,
                    "observations": {
                        "inference_attempts": len(failing_inference.calls),
                        "task_status": task_after["status"],
                        "error_code": error_event["error"]["code"],
                        "work_status": (await stack.store.get_work(work_id)).status,
                    },
                    "model_calls": llm.calls,
                }
            )

            # ------------------------------------------------------------ P-06 (P1 通用对话)
            await reset(database)
            llm = RecordingLLM(real_gateway)
            stack, bus, principal, user_id, profile_id = await base_setup(database, llm=llm, tmp_path=tmp_path)
            work1, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id, title="第一件青花作品")
            work2, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id, title="第二件青花作品")
            await run_analysis(stack, principal, work2, "p06-analysis")
            chat = await stack.agent_service.create_session(
                principal,
                AgentSessionCreateRequest(
                    session_type="chat", work_id=None, message="我有哪些作品？第二件作品的分析怎么样？"
                ),
            )
            await stack.agent_service.drain()
            chat_id = chat["session_id"]
            chat_state = await stack.agent_service.get_session(principal, chat_id)
            tool_calls = (await stack.agent_service.list_tool_calls(principal, chat_id))["items"]
            messages = await stack.agent_service.list_messages(principal, chat_id)
            reply = next(
                (
                    item["content"]
                    for item in reversed(messages["items"])
                    if item["sender"] == "agent" and item["content_type"] == "text"
                ),
                "",
            )
            called_tools = [item["tool_name"] for item in tool_calls]
            results.append(
                {
                    "case": "P-06",
                    "status": (
                        "passed" if chat_state["status"] == "completed" and reply and called_tools else "observation"
                    ),
                    "prompt_versions": prompt_info,
                    "observations": {
                        "final_status": chat_state["status"],
                        "tools_called": called_tools,
                        "reply_preview": reply[:400],
                        "work_count": 2,
                    },
                    "model_calls": llm.calls,
                }
            )

            # ------------------------------------------------------------ P-07
            await reset(database)
            llm = RecordingLLM(real_gateway)
            stack, bus, principal, user_id, profile_id = await base_setup(database, llm=llm, tmp_path=tmp_path)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id, status="matched")
            generated = await stack.publish_service.generate_copy(
                principal, GenerateCopyRequest(work_id=work_id, versions=["ecommerce", "social", "exhibition"])
            )
            await stack.agent_service.drain()
            session_id = generated["session_id"]
            review_state = await stack.agent_service.get_session(principal, session_id)
            drafts = await stack.publish_service.list_drafts(principal, work_id=work_id)
            approved = await stack.agent_service.confirm(
                principal, session_id, AgentConfirmRequest(action="approve", expected_phase="reviewing")
            )
            final_state = await stack.agent_service.get_session(principal, session_id)
            records = await stack.publish_service.list_records(principal, work_id=work_id)
            drafts_after = await stack.publish_service.list_drafts(principal, work_id=work_id)
            tool_calls = (await stack.agent_service.list_tool_calls(principal, session_id))["items"]
            copy_call = next(item for item in tool_calls if item["tool_name"] == "generate_copywriting")
            results.append(
                {
                    "case": "P-07",
                    "status": (
                        "passed"
                        if review_state["phase"] == "reviewing"
                        and drafts["total"] == 3
                        and final_state["status"] == "completed"
                        and records["total"] == 0
                        else "failed"
                    ),
                    "prompt_versions": prompt_info,
                    "observations": {
                        "review_phase": review_state["phase"],
                        "draft_count": drafts["total"],
                        "draft_statuses_after_approve": [item["status"] for item in drafts_after["items"]],
                        "publish_record_count": records["total"],
                        "copy_degraded": copy_call["tool_output"].get("degraded") if copy_call["tool_output"] else None,
                        "first_draft_title": drafts["items"][0]["title"] if drafts["items"] else None,
                        "first_draft_chars": len(drafts["items"][0]["content"]) if drafts["items"] else 0,
                        "approve_action": approved["action"],
                    },
                    "model_calls": llm.calls,
                }
            )

            # ------------------------------------------------------------ P-08 (预算硬熔断)
            await reset(database)
            providers = [
                ProviderConfig(
                    name="primary",
                    base_url=real_settings.llm_base_url or "",
                    api_key=real_settings.llm_api_key or "",
                    text_models=(real_settings.llm_text_model or "",),
                )
            ]
            guard = BudgetGuard(
                limits=BudgetLimits(
                    session_token_limit=1,
                    session_cost_limit=Decimal("100"),
                    user_daily_token_limit=100000,
                    user_daily_cost_limit=Decimal("100"),
                    global_daily_cost_limit=Decimal("100"),
                ),
                price=ModelPrice.free("glm-4-flash-250414"),
            )
            budget_gateway = MultiProviderGateway(providers, budget=guard)
            stack, bus, principal, user_id, profile_id = await base_setup(
                database, llm=budget_gateway, tmp_path=tmp_path
            )
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id, status="matched")
            generated = await stack.publish_service.generate_copy(
                principal, GenerateCopyRequest(work_id=work_id, versions=["ecommerce", "social"])
            )
            await stack.agent_service.drain()
            session_id = generated["session_id"]
            state = await stack.agent_service.get_session(principal, session_id)
            events = await bus.read_after(f"agent:{session_id}", 0)
            error_event = next((item for item in events if item["type"] == "error"), None)
            drafts = await stack.publish_service.list_drafts(principal, work_id=work_id)
            results.append(
                {
                    "case": "P-08",
                    "status": (
                        "passed"
                        if state["status"] == "failed"
                        and error_event is not None
                        and error_event["error"]["code"] == 42901
                        and drafts["total"] == 0
                        else "failed"
                    ),
                    "prompt_versions": prompt_info,
                    "observations": {
                        "session_status": state["status"],
                        "session_phase": state["phase"],
                        "error_code": error_event["error"]["code"] if error_event else None,
                        "error_message": error_event["error"]["message"] if error_event else None,
                        "drafts_created": drafts["total"],
                        "budget_tier_limit": "session_token_limit=1",
                    },
                    "model_calls": [],
                }
            )

            summary = {
                "evaluated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "prompt_versions": prompt_info,
                "environment": {
                    "llm_base_url_configured": bool(real_settings.llm_base_url),
                    "text_models": [real_settings.llm_text_model, real_settings.llm_text_fallback],
                    "vl_models": [real_settings.llm_vl_model, real_settings.llm_vl_fallback],
                    "image_inference": (
                        "FakeInference（未部署本地模型推理服务，仅替代图像预测输入；" "文本/视觉调用为真实模型）"
                    ),
                    "database": "PostgreSQL 16 + pgvector（pgserver 临时实例，alembic upgrade head）",
                },
                "cases": results,
                "passed": sum(1 for item in results if item["status"] == "passed"),
                "total": len(results),
            }
            output_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            assert summary["passed"] >= 6, summary
        finally:
            await database.dispose()

    asyncio.run(scenario())


def each_prompt_versions() -> dict[str, str]:
    return {
        "analysis": get_prompt("analysis").prompt_version,
        "market_match": get_prompt("market_match").prompt_version,
        "copywriting": get_prompt("copywriting").prompt_version,
        "chat": get_prompt("chat").prompt_version,
    }


def stack_registry():
    from app.agent.tools import ToolRegistry

    return ToolRegistry.with_default_contracts()
