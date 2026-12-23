"""真实 PostgreSQL / Redis 端到端接口测试：按需求 6.4 演示脚本打通后端闭环（P3-29）。"""

from __future__ import annotations

import asyncio
import io

import httpx
import pytest
from PIL import Image
from sqlalchemy import text

from app.agent.bootstrap import build_agent_stack
from app.core.config import Settings
from app.main import create_app
from app.services.tasks import TaskWorker
from app.worker.handlers import build_worker_handlers
from tests.auth_support import buyer_payload, inheritor_payload
from tests.integration.helpers import (
    FakeInference,
    FakeLLM,
    integration_settings,
    seed_knowledge,
    seed_market_samples,
)

pytestmark = pytest.mark.integration


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (480, 360), (235, 230, 220)).save(buffer, format="PNG")
    return buffer.getvalue()


async def _register(client: httpx.AsyncClient, app, *, role: str):
    if role == "inheritor":
        target_type, target = "phone", "13800139001"
        payload = inheritor_payload(username="demo_artist", phone=target, real_name="演示传承人")
    else:
        target_type, target = "email", "demo_buyer@example.com"
        payload = buyer_payload(username="demo_buyer", email=target, company_name="演示买手工作室")
    code_response = await client.post(
        "/api/v1/auth/verification-codes",
        json={"target_type": target_type, "target": target, "purpose": "register"},
    )
    assert code_response.status_code == 202, code_response.text
    code = app.state.verification_channel.latest_code(target_type=target_type, target=target, purpose="register")
    assert code is not None
    payload["challenge_id"] = code_response.json()["data"]["challenge_id"]
    payload["verification_code"] = code
    registered = await client.post("/api/v1/auth/register", json=payload)
    assert registered.status_code == 201, registered.text
    data = registered.json()["data"]
    return data["user"], data["access_token"]


def test_demo_script_end_to_end_on_real_stack(clean_db, redis_url, clean_redis, tmp_path) -> None:
    async def scenario() -> None:
        settings: Settings = integration_settings(clean_db, redis_url, tmp_path)
        app = create_app(settings)
        database = app.state.database
        old_stack = app.state.agent_stack
        stack = build_agent_stack(
            settings=settings,
            database=database,
            storage=app.state.object_storage,
            publisher=app.state.ws_publisher,
            llm=FakeLLM(),
            inference=FakeInference(),
            limiter=app.state.rate_limiter,
            metrics=app.state.metrics,
        )
        app.state.agent_stack = stack
        app.state.agent_service = stack.agent_service
        app.state.agent_store = stack.store
        app.state.analysis_service = stack.analysis_service
        app.state.task_queue = stack.task_queue
        if old_stack is not None and old_stack.task_queue is not None:
            await old_stack.task_queue.close()
        try:
            await seed_knowledge(database)
            await seed_market_samples(database)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                inheritor, inheritor_token = await _register(client, app, role="inheritor")
                assert inheritor["role"] == "inheritor" and inheritor["cert_status"] == "verified"
                buyer, buyer_token = await _register(client, app, role="buyer")
                inheritor_headers = {"Authorization": f"Bearer {inheritor_token}"}
                buyer_headers = {"Authorization": f"Bearer {buyer_token}"}

                # 上传图片（主图 1 张，另 2 张仅展示）
                uploaded_ids = []
                for index in range(3):
                    uploaded = await client.post(
                        "/api/v1/works/upload-image",
                        headers=inheritor_headers,
                        files={"file": (f"sample_{index}.png", _png_bytes(), "image/png")},
                        data={"purpose": "work"},
                    )
                    assert uploaded.status_code == 201, uploaded.text
                    uploaded_ids.append(uploaded.json()["data"]["image_id"])

                created = await client.post(
                    "/api/v1/works",
                    headers={**inheritor_headers, "Idempotency-Key": "demo-work-create-1"},
                    json={
                        "title": "青花缠枝莲纹梅瓶",
                        "description": "景德镇手工拉坯绘制青花缠枝莲纹梅瓶。",
                        "craft_type": "ceramic",
                        "sub_type": "blue_and_white",
                        "style_tags": ["traditional_pattern"],
                        "image_ids": uploaded_ids,
                    },
                )
                assert created.status_code == 201, created.text
                work_id = created.json()["data"]["id"]
                assert created.json()["data"]["status"] == "draft"
                assert len(created.json()["data"]["images"]) == 3
                assert created.json()["data"]["images"][0]["is_primary"] is True

                # 提交分析任务并由 Worker 执行真实状态图
                analysis = await client.post(
                    f"/api/v1/works/{work_id}/analysis",
                    headers={**inheritor_headers, "Idempotency-Key": "demo-analysis-1"},
                    json={"expected_status": "draft", "knowledge_top_k": 3},
                )
                assert analysis.status_code == 202, analysis.text
                task_id = analysis.json()["data"]["task_id"]
                assert analysis.json()["data"]["session_id"] > 0
                worker = TaskWorker(stack.task_store, build_worker_handlers(stack))
                processed = await worker.run_once()
                assert processed is not None and processed.id == task_id

                task_detail = await client.get(f"/api/v1/analysis-tasks/{task_id}", headers=inheritor_headers)
                assert task_detail.status_code == 200, task_detail.text
                assert task_detail.json()["data"]["status"] == "succeeded"
                report = await client.get(f"/api/v1/works/{work_id}/analysis", headers=inheritor_headers)
                assert report.status_code == 200, report.text
                report_data = report.json()["data"]
                assert report_data["craft_type_pred"] == "ceramic"
                assert report_data["sub_type_pred"] == "blue_and_white"
                assert report_data["suggestions"] and report_data["grad_cam_urls"]
                assert report_data["vl_review"]["is_degraded"] is False
                assert report_data["quality_score"] == 82.0

                # 知识检索（关键词降级仍返回带来源分块）
                search = await client.get(
                    "/api/v1/knowledge/search",
                    headers=inheritor_headers,
                    params={"query": "青花瓷 发色技法", "craft_type": "ceramic", "sub_type": "blue_and_white"},
                )
                assert search.status_code == 200, search.text
                assert search.json()["data"]["items"]

                # 市场匹配与定价确认：analyzed → matched
                trends = await client.get(
                    "/api/v1/market/trends",
                    headers=inheritor_headers,
                    params={"craft_type": "ceramic", "time_range": "12m"},
                )
                assert trends.status_code == 200 and trends.json()["data"]["sample_count"] == 6
                pricing = await client.post(
                    "/api/v1/market/pricing",
                    headers=inheritor_headers,
                    json={
                        "work_id": work_id,
                        "material_cost": "320.00",
                        "hours_spent": 36,
                        "hourly_rate": "20.00",
                    },
                )
                assert pricing.status_code == 200, pricing.text
                pricing_data = pricing.json()["data"]
                confirmed = await client.post(
                    f"/api/v1/market/pricing/{pricing_data['pricing_id']}/confirm",
                    headers={**inheritor_headers, "Idempotency-Key": "demo-pricing-confirm-1"},
                    json={
                        "price_min": pricing_data["suggested_min"],
                        "price_max": pricing_data["suggested_max"],
                        "note": "演示确认",
                        "expected_work_status": "analyzed",
                    },
                )
                assert confirmed.status_code == 200, confirmed.text
                assert confirmed.json()["data"]["work"]["status"] == "matched"

                # 生成文案（≥2 版）→ 编辑保存 → 确认站内发布
                copy = await client.post(
                    "/api/v1/publish/generate-copy",
                    headers={**inheritor_headers, "Idempotency-Key": "demo-copy-generate-1"},
                    json={"work_id": work_id},
                )
                assert copy.status_code == 202, copy.text
                await stack.agent_service.drain()
                drafts = await client.get(
                    "/api/v1/publish/drafts", headers=inheritor_headers, params={"work_id": work_id}
                )
                assert drafts.status_code == 200, drafts.text
                draft_items = drafts.json()["data"]["items"]
                assert len(draft_items) >= 2
                draft = draft_items[0]
                updated = await client.put(
                    f"/api/v1/publish/drafts/{draft['draft_id']}",
                    headers=inheritor_headers,
                    json={
                        "title": "青花缠枝莲纹梅瓶 · 手工匠心",
                        "content": "景德镇手工拉坯，青花分水层次清晰，适合作为茶室陈设。",
                        "version": draft["version"],
                    },
                )
                assert updated.status_code == 200, updated.text
                updated_draft = updated.json()["data"]
                published = await client.post(
                    "/api/v1/publish/confirm",
                    headers={**inheritor_headers, "Idempotency-Key": "demo-publish-confirm-1"},
                    json={
                        "work_id": work_id,
                        "draft_id": updated_draft["draft_id"],
                        "expected_draft_version": updated_draft["version"],
                        "platform": "heritage_link",
                        "title": updated_draft["title"],
                        "content": updated_draft["content"],
                    },
                )
                assert published.status_code == 201, published.text
                assert published.json()["data"]["status"] == "published"
                work_after_publish = await client.get(f"/api/v1/works/{work_id}", headers=inheritor_headers)
                assert work_after_publish.json()["data"]["status"] == "published"

                # 买家浏览、提交意向；传承人收到通知并处理
                public_list = await client.get(
                    "/api/v1/works", headers=buyer_headers, params={"keyword": "青花缠枝莲纹梅瓶"}
                )
                assert public_list.status_code == 200
                assert any(item["id"] == work_id for item in public_list.json()["data"]["items"])
                work_detail = await client.get(f"/api/v1/works/{work_id}", headers=buyer_headers)
                assert work_detail.status_code == 200 and work_detail.json()["data"]["status"] == "published"

                intention = await client.post(
                    f"/api/v1/market/works/{work_id}/interests",
                    headers={**buyer_headers, "Idempotency-Key": "demo-intention-1"},
                    json={
                        "message": "希望采购用于文创联名开发",
                        "contact_method": "phone",
                        "contact_value": "13800138000",
                        "quantity": 2,
                        "intended_price": "2680.00",
                        "expected_delivery_at": "2026-12-30",
                    },
                )
                assert intention.status_code == 201, intention.text
                intention_id = intention.json()["data"]["intention_id"]
                assert intention.json()["data"]["status"] == "pending"

                notifications = await client.get("/api/v1/notifications", headers=inheritor_headers)
                assert notifications.status_code == 200
                assert notifications.json()["data"]["unread_count"] == 1
                notification_id = notifications.json()["data"]["items"][0]["notification_id"]
                marked = await client.put(f"/api/v1/notifications/{notification_id}/read", headers=inheritor_headers)
                assert marked.status_code == 200 and marked.json()["data"]["is_read"] is True

                received = await client.get("/api/v1/market/interests/received", headers=inheritor_headers)
                assert received.status_code == 200
                assert received.json()["data"]["total"] == 1
                assert received.json()["data"]["items"][0]["intention_id"] == intention_id
                reply = await client.post(
                    f"/api/v1/market/interests/{intention_id}/replies",
                    headers=inheritor_headers,
                    json={"message": "欢迎到工作室查看实物"},
                )
                assert reply.status_code == 201, reply.text
                accepted = await client.patch(
                    f"/api/v1/market/interests/{intention_id}/status",
                    headers=inheritor_headers,
                    json={"status": "accepted", "expected_status": "pending"},
                )
                assert accepted.status_code == 200, accepted.text
                assert accepted.json()["data"]["status"] == "accepted"

                buyer_notifications = await client.get("/api/v1/notifications", headers=buyer_headers)
                assert buyer_notifications.status_code == 200
                assert buyer_notifications.json()["data"]["unread_count"] == 2
                sent = await client.get("/api/v1/market/interests/sent", headers=buyer_headers)
                assert sent.status_code == 200 and sent.json()["data"]["items"][0]["status"] == "accepted"

                # 监控端点包含 HTTP 与真实使用 Fake LLM 的 token/调用指标
                metrics = await client.get("/metrics")
                assert metrics.status_code == 200
                assert "http_requests_total" in metrics.text
                assert "llm_calls_total" in metrics.text and "llm_tokens_total" in metrics.text

                async with database.session_factory() as session:
                    counts = (
                        (
                            await session.execute(
                                text(
                                    "SELECT (SELECT COUNT(*) FROM connection_intentions) AS intentions, "
                                    "(SELECT COUNT(*) FROM intention_replies) AS replies, "
                                    "(SELECT COUNT(*) FROM notifications) AS notifications, "
                                    "(SELECT COUNT(*) FROM publish_records WHERE status = 'published') AS publishes"
                                )
                            )
                        )
                        .mappings()
                        .one()
                    )
                    assert (
                        counts["intentions"] == 1
                        and counts["replies"] == 1
                        and counts["publishes"] == 1
                        and counts["notifications"] == 3
                    )
        finally:
            if stack.task_queue is not None:
                await stack.task_queue.close()
            await database.dispose()

    asyncio.run(scenario())
