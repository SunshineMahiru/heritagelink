"""真实 PostgreSQL / Redis 集成测试：智能体会话、分析任务、定价、文案与发布全链路。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.agent.bootstrap import build_agent_stack
from app.db.session import Database
from app.schemas.agent import (
    AgentConfirmRequest,
    AgentMessageCreateRequest,
    AgentSessionCreateRequest,
    AnalysisTaskCreateRequest,
)
from app.schemas.publish import GenerateCopyRequest, PublishConfirmRequest
from app.services.inference import InferenceError
from app.services.tasks import TaskWorker
from app.services.ws_events import InMemoryEventBus, WsEventPublisher
from app.storage.objects import LocalObjectStorage
from app.worker.handlers import build_worker_handlers
from tests.integration.helpers import (
    FakeInference,
    FakeLLM,
    default_prediction,
    integration_settings,
    seed_buyer,
    seed_inheritor,
    seed_knowledge,
    seed_market_samples,
    seed_work,
)

pytestmark = pytest.mark.integration


def _principal(user_id: int, role: str = "inheritor"):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _stack(settings, database, tmp_path, *, publisher, llm=None, inference=None):
    storage = LocalObjectStorage(tmp_path / "uploads", secret="test-secret", public_base_url="http://testserver")
    return build_agent_stack(
        settings=settings,
        database=database,
        storage=storage,
        publisher=publisher,
        llm=llm or FakeLLM(),
        inference=inference or FakeInference(),
    )


def test_analysis_flow_runs_on_real_database_and_emits_verified_events(clean_db, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        try:
            bus = InMemoryEventBus()
            publisher = WsEventPublisher(bus)
            llm = FakeLLM()
            inference = FakeInference()
            stack = _stack(settings, database, tmp_path, publisher=publisher, llm=llm, inference=inference)
            user_id, profile_id = await seed_inheritor(database)
            doc_id = await seed_knowledge(database)
            await seed_market_samples(database)
            await seed_buyer(database)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id)
            principal = _principal(user_id)

            task = await stack.analysis_service.create_analysis_task(
                principal,
                work_id,
                AnalysisTaskCreateRequest(knowledge_top_k=3, expected_status="draft"),
                idempotency_key="analysis-key-1",
            )
            assert task["status"] == "queued" and task["phase"] == "queued"
            assert task["session_id"] > 0 and task["result_work_id"] is None
            assert (await stack.store.get_work(work_id)).status == "analyzing"

            worker = TaskWorker(stack.task_store, build_worker_handlers(stack))
            processed = await worker.run_once()
            assert processed is not None and processed.id == task["task_id"]

            task_after = await stack.analysis_service.get_analysis_task(principal, task["task_id"])
            assert task_after["status"] == "succeeded", task_after.get("error")
            assert task_after["phase"] == "completed" and task_after["result_work_id"] == work_id
            assert (await stack.store.get_work(work_id)).status == "analyzed"

            analysis = await stack.analysis_service.get_work_analysis(principal, work_id)
            assert analysis["craft_type_pred"] == "ceramic"
            assert analysis["craft_confidence"] == 0.92
            assert analysis["sub_type_pred"] == "blue_and_white"
            assert analysis["style_tags"][0]["code"] == "traditional_pattern"
            assert analysis["vl_review"]["is_degraded"] is False
            assert analysis["quality_score"] == 82.0
            assert analysis["suggestions"] and analysis["suggestions"][0]["reference"]["doc_id"] == doc_id
            assert analysis["model_version"]["image"] == "test-cls-v1"
            assert analysis["model_version"]["text"] == "fake-text-model"

            async with database.session_factory() as session:
                dims = (
                    await session.execute(
                        text("SELECT vector_dims(style_vector) FROM work_analysis WHERE work_id = :work_id"),
                        {"work_id": work_id},
                    )
                ).scalar_one()
            assert dims == 512

            session_state = await stack.agent_service.get_session(principal, task["session_id"])
            assert session_state["status"] == "completed" and session_state["phase"] == "completed"
            assert session_state["total_tokens"] == 50
            tool_calls = (await stack.agent_service.list_tool_calls(principal, task["session_id"]))["items"]
            tool_names = [item["tool_name"] for item in tool_calls]
            assert tool_names == ["analyze_work_image", "search_knowledge", "generate_suggestions"]
            assert all(item["status"] == "success" for item in tool_calls)
            serialized = json.dumps(tool_calls, ensure_ascii=False)
            assert "signature=" not in serialized and "test-secret" not in serialized
            messages = await stack.agent_service.list_messages(principal, task["session_id"])
            assert any(item["sender"] == "agent" and item["content_type"] == "json" for item in messages["items"])

            events = await bus.read_after(f"agent:{task['session_id']}", 0)
            assert [item["sequence"] for item in events] == list(range(1, len(events) + 1))
            types = [item["type"] for item in events]
            assert "progress" in types and "tool_call" in types and "completed" in types
            completed = next(item for item in events if item["type"] == "completed")
            assert completed["result"]["work_id"] == work_id
            assert completed["result"]["analysis_id"] == analysis["task_id"] or completed["result"]["analysis_id"] > 0
            task_events = await bus.read_after(f"task:{task['task_id']}", 0)
            assert task_events and all(item["task_id"] == task["task_id"] for item in task_events)
            assert "completed" in [item["type"] for item in task_events]

            # 分析结果接口权限：其他用户不可读
            with pytest.raises(Exception) as exc_info:
                await stack.analysis_service.get_work_analysis(_principal(999), work_id)
            assert getattr(exc_info.value, "code", None) in {40303, 40401}

            # 作品已 analyzed，用旧 expected_status 再提交分析返回状态冲突
            with pytest.raises(Exception) as exc_info:
                await stack.analysis_service.create_analysis_task(
                    principal,
                    work_id,
                    AnalysisTaskCreateRequest(knowledge_top_k=3, expected_status="draft"),
                    idempotency_key="analysis-key-2",
                )
            assert getattr(exc_info.value, "code", None) == 40903
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_analysis_low_confidence_confirmation_then_complete(clean_db, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        try:
            bus = InMemoryEventBus()
            publisher = WsEventPublisher(bus)
            low = default_prediction(craft_confidence=0.45, sub_confidence=0.5)
            stack = _stack(settings, database, tmp_path, publisher=publisher, inference=FakeInference(low))
            user_id, profile_id = await seed_inheritor(database)
            doc_id = await seed_knowledge(database)
            await seed_market_samples(database)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id)
            principal = _principal(user_id)

            task = await stack.analysis_service.create_analysis_task(
                principal,
                work_id,
                AnalysisTaskCreateRequest(knowledge_top_k=3, expected_status="draft"),
                idempotency_key="low-confidence-key",
            )
            worker = TaskWorker(stack.task_store, build_worker_handlers(stack))
            await worker.run_once()
            session_id = task["session_id"]
            session_state = await stack.agent_service.get_session(principal, session_id)
            assert session_state["status"] == "active"
            assert session_state["phase"] == "waiting_craft_confirmation"
            assert (await stack.store.get_work(work_id)).status == "analyzed"
            partial = await stack.analysis_service.get_work_analysis(principal, work_id)
            assert partial["suggestions"] == []
            assert partial["craft_confidence"] == 0.45
            events = await bus.read_after(f"agent:{session_id}", 0)
            assert any(item["phase"] == "waiting_craft_confirmation" for item in events if item["type"] == "progress")

            # 参数校验：无效编码被拒绝，不破坏会话
            with pytest.raises(Exception) as exc_info:
                await stack.agent_service.send_message(
                    principal, session_id, AgentMessageCreateRequest(message='{"craft_type":"jade"}')
                )
            assert getattr(exc_info.value, "code", None) == 40001

            message = await stack.agent_service.send_message(
                principal,
                session_id,
                AgentMessageCreateRequest(message='{"craft_type":"ceramic","sub_type":"blue_and_white"}'),
            )
            assert message["session"]["phase"] == "searching"
            await stack.agent_service.drain()
            session_state = await stack.agent_service.get_session(principal, session_id)
            assert session_state["status"] == "completed"
            assert session_state["phase"] == "completed"
            final = await stack.analysis_service.get_work_analysis(principal, work_id)
            assert final["craft_type_pred"] == "ceramic" and final["craft_confidence"] == 0.45
            assert final["suggestions"] and final["suggestions"][0]["reference"]["doc_id"] == doc_id
            events = await bus.read_after(f"agent:{session_id}", 0)
            assert "completed" in [item["type"] for item in events]
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_analysis_failure_retries_then_rolls_back_work_to_draft(clean_db, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        try:
            bus = InMemoryEventBus()
            publisher = WsEventPublisher(bus)
            failure = InferenceError("MODEL_TIMEOUT", "模型推理超时", retryable=True)
            inference = FakeInference(error=failure)
            stack = _stack(settings, database, tmp_path, publisher=publisher, inference=inference)
            user_id, profile_id = await seed_inheritor(database)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id)
            principal = _principal(user_id)

            task = await stack.analysis_service.create_analysis_task(
                principal,
                work_id,
                AnalysisTaskCreateRequest(knowledge_top_k=3, expected_status="draft"),
                idempotency_key="failure-key",
            )
            worker = TaskWorker(stack.task_store, build_worker_handlers(stack))
            result = await worker.run_once()
            assert result is not None and result.status == "failed"
            assert len(inference.calls) == 3  # 初次执行 + 最多 2 次重试
            task_after = await stack.analysis_service.get_analysis_task(principal, task["task_id"])
            assert task_after["status"] == "failed"
            assert task_after["error"]["code"] == "MODEL_TIMEOUT"
            assert task_after["result_work_id"] is None
            assert (await stack.store.get_work(work_id)).status == "draft"
            session_state = await stack.agent_service.get_session(principal, task["session_id"])
            assert session_state["status"] == "failed" and session_state["phase"] == "failed"
            with pytest.raises(Exception) as exc_info:
                await stack.analysis_service.get_work_analysis(principal, work_id)
            assert getattr(exc_info.value, "code", None) == 40903
            tool_calls = (await stack.agent_service.list_tool_calls(principal, task["session_id"]))["items"]
            assert len(tool_calls) == 3 and all(item["status"] == "error" for item in tool_calls)
            events = await bus.read_after(f"agent:{task['session_id']}", 0)
            error_event = next(item for item in events if item["type"] == "error")
            assert error_event["status"] == "failed" and error_event["phase"] == "failed"
            assert error_event["error"]["code"] == 50002 and error_event["retryable"] is False
            assert "completed" not in [item["type"] for item in events]
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_market_pricing_copywriting_review_and_publish_full_flow(clean_db, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        try:
            bus = InMemoryEventBus()
            publisher = WsEventPublisher(bus)
            stack = _stack(settings, database, tmp_path, publisher=publisher)
            user_id, profile_id = await seed_inheritor(database)
            await seed_knowledge(database)
            await seed_market_samples(database)
            await seed_buyer(database)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id)
            principal = _principal(user_id)

            # 先完成分析
            task = await stack.analysis_service.create_analysis_task(
                principal,
                work_id,
                AnalysisTaskCreateRequest(knowledge_top_k=3, expected_status="draft"),
                idempotency_key="flow-analysis",
            )
            worker = TaskWorker(stack.task_store, build_worker_handlers(stack))
            await worker.run_once()
            assert (await stack.analysis_service.get_analysis_task(principal, task["task_id"]))["status"] == "succeeded"

            # 市场匹配会话：先进入等待定价输入
            market = await stack.agent_service.create_session(
                principal, AgentSessionCreateRequest(session_type="market_match", work_id=work_id)
            )
            market_session = market["session_id"]
            await stack.agent_service.drain()
            state = await stack.agent_service.get_session(principal, market_session)
            assert state["status"] == "active" and state["phase"] == "waiting_pricing_inputs"
            events = await bus.read_after(f"agent:{market_session}", 0)
            assert any("定价" in (item.get("current_step") or "") for item in events if item["type"] == "progress")

            # 提交定价输入 -> pricing -> confirming
            await stack.agent_service.send_message(
                principal,
                market_session,
                AgentMessageCreateRequest(message='{"material_cost":"200.00","hours_spent":10,"hourly_rate":"50.00"}'),
            )
            await stack.agent_service.drain()
            state = await stack.agent_service.get_session(principal, market_session)
            assert state["phase"] == "confirming"
            events = await bus.read_after(f"agent:{market_session}", 0)
            confirm_event = next(item for item in events if item["type"] == "confirm_required")
            assert confirm_event["confirmation_type"] == "pricing"
            assert confirm_event["payload"]["currency"] == "CNY"
            assert confirm_event["allowed_actions"] == ["approve", "modify", "reject"]

            # 管理确认前修改材料成本并重新计算
            modified = await stack.agent_service.confirm(
                principal,
                market_session,
                AgentConfirmRequest(
                    action="modify",
                    expected_phase="confirming",
                    modifications={"material_cost": "300.00", "hours_spent": 10, "hourly_rate": "50.00"},
                ),
            )
            assert modified["action"] == "modify"
            state = await stack.agent_service.get_session(principal, market_session)
            assert state["phase"] == "confirming"
            events = await bus.read_after(f"agent:{market_session}", 0)
            confirm_events = [item for item in events if item["type"] == "confirm_required"]
            assert len(confirm_events) == 2
            assert float(confirm_events[-1]["payload"]["suggested_price"]) > float(
                confirm_events[0]["payload"]["suggested_price"]
            )

            # 确认定价并继续生成文案
            approved = await stack.agent_service.confirm(
                principal,
                market_session,
                AgentConfirmRequest(action="approve", expected_phase="confirming", needs_copywriting=True),
            )
            assert approved["needs_copywriting"] is True
            state = await stack.agent_service.get_session(principal, market_session)
            assert state["phase"] == "reviewing"
            work = await stack.store.get_work(work_id)
            assert work.status == "matched" and work.price_min is not None and work.price_max is not None
            drafts = await stack.publish_service.list_drafts(principal, work_id=work_id)
            assert drafts["total"] == 3
            assert all(item["source"] == "agent" and item["status"] == "draft" for item in drafts["items"])

            first_draft = drafts["items"][0]
            # 修改草稿后再确认
            modify = await stack.agent_service.confirm(
                principal,
                market_session,
                AgentConfirmRequest(
                    action="modify",
                    expected_phase="reviewing",
                    modifications={
                        "draft_id": first_draft["draft_id"],
                        "title": "修订后的文案标题",
                        "content": "修订后的文案正文，保留作品事实描述。",
                    },
                ),
            )
            assert modify["action"] == "modify"
            reviewed = await stack.publish_service.get_draft(principal, first_draft["draft_id"])
            assert reviewed["title"] == "修订后的文案标题" and reviewed["version"] == first_draft["version"] + 1

            approve_copy = await stack.agent_service.confirm(
                principal,
                market_session,
                AgentConfirmRequest(action="approve", expected_phase="reviewing"),
            )
            assert approve_copy["action"] == "approve"
            state = await stack.agent_service.get_session(principal, market_session)
            assert state["status"] == "completed" and state["phase"] == "completed"
            approved_draft = await stack.publish_service.get_draft(principal, first_draft["draft_id"])
            assert approved_draft["status"] == "approved"

            # 确认发布到站内
            record = await stack.publish_service.confirm_publish(
                principal,
                PublishConfirmRequest(
                    work_id=work_id,
                    draft_id=first_draft["draft_id"],
                    expected_draft_version=approved_draft["version"],
                    platform="heritage_link",
                    title=approved_draft["title"],
                    content=approved_draft["content"],
                ),
            )
            assert record["status"] == "published"
            assert record["published_url"] == f"http://testserver/works/{work_id}"
            work_after = await stack.store.get_work(work_id)
            assert work_after.status == "published"
            records = await stack.publish_service.list_records(principal, work_id=work_id)
            assert records["total"] == 1 and records["items"][0]["publish_record_id"] == record["publish_record_id"]

            # 工具调用与确认记录写入数据库
            tool_calls = (await stack.agent_service.list_tool_calls(principal, market_session))["items"]
            names = [item["tool_name"] for item in tool_calls]
            for expected in ("query_market_trend", "match_buyers", "calculate_pricing", "generate_copywriting"):
                assert expected in names
            async with database.session_factory() as session:
                confirm_count = (
                    await session.execute(
                        text("SELECT COUNT(*) FROM agent_confirmations WHERE session_id = :session_id"),
                        {"session_id": market_session},
                    )
                ).scalar_one()
            assert confirm_count >= 4
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_publish_generate_copy_session_and_reject_flow(clean_db, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        try:
            bus = InMemoryEventBus()
            publisher = WsEventPublisher(bus)
            stack = _stack(settings, database, tmp_path, publisher=publisher)
            user_id, profile_id = await seed_inheritor(database)
            await seed_knowledge(database)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id, status="matched")
            principal = _principal(user_id)

            generated = await stack.publish_service.generate_copy(
                principal, GenerateCopyRequest(work_id=work_id, versions=["ecommerce", "social"])
            )
            assert generated["status"] == "active" and generated["phase"] == "copywriting"
            assert generated["requested_versions"] == ["ecommerce", "social"]
            await stack.agent_service.drain()
            session_id = generated["session_id"]
            state = await stack.agent_service.get_session(principal, session_id)
            assert state["status"] == "active" and state["phase"] == "reviewing"
            drafts = await stack.publish_service.list_drafts(principal, work_id=work_id)
            assert drafts["total"] == 2
            events = await bus.read_after(f"agent:{session_id}", 0)
            assert any(
                item["type"] == "confirm_required" and item["confirmation_type"] == "copywriting" for item in events
            )

            rejected = await stack.agent_service.confirm(
                principal,
                session_id,
                AgentConfirmRequest(action="reject", expected_phase="reviewing"),
            )
            assert rejected["action"] == "reject"
            state = await stack.agent_service.get_session(principal, session_id)
            assert state["status"] == "completed"
            drafts_after = await stack.publish_service.list_drafts(principal, work_id=work_id)
            assert all(item["status"] == "rejected" for item in drafts_after["items"])
            work = await stack.store.get_work(work_id)
            assert work.status == "matched"
            assert (await stack.publish_service.list_records(principal, work_id=work_id))["total"] == 0
        finally:
            await database.dispose()

    asyncio.run(scenario())
