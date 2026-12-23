"""真实 PostgreSQL / Redis 基础设施集成测试：上传、作品、发布、幂等、限流、撤销、票据、事件与队列。"""

from __future__ import annotations

import asyncio
import io
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from PIL import Image
from sqlalchemy import text

from app.core.errors import ApiError
from app.core.idempotency import IdempotencyService, SqlAlchemyIdempotencyStore
from app.core.rate_limit import RedisRateLimiter
from app.core.security import RedisRevocationStore
from app.db.publish_store import SqlAlchemyPublishStore
from app.db.session import Database
from app.db.uploads_store import SqlAlchemyUploadStore
from app.db.works_store import SqlAlchemyWorksStore
from app.schemas.publish import DraftCreateRequest, DraftRejectRequest, DraftUpdateRequest, PublishConfirmRequest
from app.schemas.works import WorkCreateRequest, WorkUpdateRequest
from app.services.publish import PublishService
from app.services.uploads import UploadService
from app.services.works import WorksService
from app.services.ws_events import ProgressSnapshot, RedisEventBus, WsEventPublisher, publish_snapshot
from app.services.ws_tickets import RedisTicketStore, TicketRecord
from app.storage.objects import LocalObjectStorage
from app.worker.runner import STREAM_NAME, RedisStreamTaskQueue
from tests.integration.helpers import integration_settings, seed_inheritor, seed_work

pytestmark = pytest.mark.integration


def _principal(user_id: int, role: str = "inheritor"):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _png_bytes(size: tuple[int, int] = (320, 300)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (30, 80, 140)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_upload_and_work_sql_roundtrip_with_signed_urls(clean_db, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        try:
            storage = LocalObjectStorage(
                tmp_path / "uploads", secret="test-secret", public_base_url="http://testserver"
            )
            user_id, _ = await seed_inheritor(database)
            principal = _principal(user_id)
            upload_service = UploadService(
                SqlAlchemyUploadStore(database),
                storage,
                clock=lambda: datetime(2026, 12, 22, 10, 0, tzinfo=UTC),
            )
            uploaded = await upload_service.upload(principal, raw=_png_bytes(), purpose="work")
            assert uploaded["width"] == 320 and uploaded["height"] == 300
            assert "signature=" in uploaded["original_url"]

            async with database.session_factory() as session:
                row = (
                    (
                        await session.execute(
                            text(
                                "SELECT owner_user_id, purpose, width, height, file_size, sha256, work_id "
                                "FROM work_images WHERE id = :id"
                            ),
                            {"id": uploaded["image_id"]},
                        )
                    )
                    .mappings()
                    .one()
                )
            assert row["owner_user_id"] == user_id and row["purpose"] == "work" and row["work_id"] is None
            assert row["file_size"] > 0 and len(row["sha256"]) == 64

            fixed_now = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
            works_service = WorksService(
                SqlAlchemyWorksStore(database), url_signer=storage.sign_stored_url, clock=lambda: fixed_now
            )
            record, images = await works_service.create(
                principal,
                WorkCreateRequest(
                    title="青花缠枝莲纹梅瓶",
                    description="景德镇手工拉坯",
                    craft_type="ceramic",
                    sub_type="blue_and_white",
                    style_tags=["traditional_pattern"],
                    image_ids=[uploaded["image_id"]],
                ),
            )
            assert record.status == "draft" and len(images) == 1 and images[0].work_id == record.id
            detail_record, detail_images = await works_service.get_detail(principal, record.id)
            assert detail_record.id == record.id
            from app.services.works import serialize_work

            payload = serialize_work(detail_record, detail_images, detail=True, url_signer=storage.sign_stored_url)
            assert "signature=" in payload["images"][0]["original_url"]
            assert payload["primary_image"]["is_primary"] is True

            updated, _ = await works_service.update(
                principal,
                record.id,
                WorkUpdateRequest(title="更新后的标题", version=1),
            )
            assert updated.title == "更新后的标题" and updated.version == 2
            await works_service.delete(principal, record.id)
            with pytest.raises(Exception) as exc_info:
                await works_service.get_detail(principal, record.id)
            assert getattr(exc_info.value, "code", None) == 40401
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_publish_sql_store_manual_draft_confirm_external_and_conflicts(clean_db, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        try:
            user_id, profile_id = await seed_inheritor(database)
            principal = _principal(user_id)
            work_id, _ = await seed_work(database, profile_id=profile_id, owner_user_id=user_id, status="matched")
            other_work_id, _ = await seed_work(
                database, profile_id=profile_id, owner_user_id=user_id, status="matched", title="第二件作品"
            )
            service = PublishService(SqlAlchemyPublishStore(database), app_base_url="http://localhost:8000")
            draft = await service.create_draft(
                principal,
                DraftCreateRequest(
                    work_id=work_id,
                    content_type="ecommerce",
                    title="原始标题",
                    content="原始正文内容，用于测试。",
                    tone="plain",
                ),
            )
            assert draft["version"] == 1 and draft["source"] == "manual"
            updated = await service.update_draft(
                principal,
                draft["draft_id"],
                DraftUpdateRequest(title="编辑后标题", content="编辑后的正文内容。", tone=None, version=1),
            )
            assert updated["version"] == 2 and updated["tone"] is None
            with pytest.raises(ApiError) as exc_info:
                await service.update_draft(
                    principal, draft["draft_id"], DraftUpdateRequest(content="并发修改", version=1)
                )
            assert exc_info.value.code == 40903

            second = await service.create_draft(
                principal,
                DraftCreateRequest(work_id=work_id, content_type="social", title="待拒绝", content="待拒绝的正文。"),
            )
            rejected = await service.reject_draft(
                principal, second["draft_id"], DraftRejectRequest(reason="暂不发布", expected_status="draft")
            )
            assert rejected["draft"]["status"] == "rejected" and rejected["work_status"] == "matched"
            assert rejected["publish_record_created"] is False

            record = await service.confirm_publish(
                principal,
                PublishConfirmRequest(
                    work_id=work_id,
                    draft_id=draft["draft_id"],
                    expected_draft_version=2,
                    platform="heritage_link",
                    title="最终标题",
                    content="最终确认正文，用于站内发布。",
                ),
            )
            assert record["status"] == "published"
            assert record["published_url"] == f"http://localhost:8000/works/{work_id}"
            assert (await SqlAlchemyWorksStore(database).get_work(work_id)).status == "published"
            stored_draft = await service.get_draft(principal, draft["draft_id"])
            assert stored_draft["status"] == "published" and stored_draft["version"] == 3
            async with database.session_factory() as session:
                row = (
                    (
                        await session.execute(
                            text("SELECT content_hash, content_version, status FROM publish_records WHERE id = :id"),
                            {"id": record["publish_record_id"]},
                        )
                    )
                    .mappings()
                    .one()
                )
            assert row["status"] == "published" and row["content_version"] == 3 and len(row["content_hash"]) == 64

            # 重复发布冲突（SQL 条件写入）
            with pytest.raises(ApiError) as exc_info:
                await service.confirm_publish(
                    principal,
                    PublishConfirmRequest(
                        work_id=work_id,
                        draft_id=draft["draft_id"],
                        expected_draft_version=3,
                        platform="heritage_link",
                        title="重复发布",
                        content="重复发布正文。",
                    ),
                )
            assert exc_info.value.code == 40903

            # 外部手工发布不改变作品状态
            external_draft = await service.create_draft(
                principal,
                DraftCreateRequest(
                    work_id=other_work_id, content_type="social", title="外部文案", content="外部发布正文。"
                ),
            )
            external = await service.confirm_publish(
                principal,
                PublishConfirmRequest(
                    work_id=other_work_id,
                    draft_id=external_draft["draft_id"],
                    expected_draft_version=1,
                    platform="external_manual",
                    title="外部文案",
                    content="外部发布正文。",
                ),
            )
            assert external["status"] == "approved" and external["external_action"] == "manual_copy"
            assert external["published_url"] is None and external["copy_text"] == "外部文案\n\n外部发布正文。"
            assert (await SqlAlchemyWorksStore(database).get_work(other_work_id)).status == "matched"
            records = await service.list_records(principal, page=1, page_size=10)
            assert records["total"] == 2
            assert [item["publish_record_id"] for item in records["items"]] == sorted(
                [item["publish_record_id"] for item in records["items"]], reverse=True
            )
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_idempotency_sql_store_replay_conflict_and_expiry(clean_db) -> None:
    async def scenario() -> None:
        import pathlib

        settings = integration_settings(clean_db, None, pathlib.Path("."))
        database = Database(settings.database_url)
        try:
            user_id, _ = await seed_inheritor(database)
            store = SqlAlchemyIdempotencyStore(database)
            service = IdempotencyService(store)
            payload = {"work_id": 1, "title": "测试"}
            assert await service.begin(user_id=user_id, method="POST", route="/r", key="k1", payload=payload) is None
            with pytest.raises(ApiError) as exc_info:
                await service.begin(user_id=user_id, method="POST", route="/r", key="k1", payload=payload)
            assert exc_info.value.code == 40901
            await service.complete(
                user_id=user_id,
                method="POST",
                route="/r",
                key="k1",
                status_code=201,
                body={"code": 0, "data": {"id": 9}},
            )
            replay = await service.begin(user_id=user_id, method="POST", route="/r", key="k1", payload=payload)
            assert replay is not None and replay.status_code == 201 and replay.body["data"]["id"] == 9
            with pytest.raises(ApiError) as exc_info:
                await service.begin(user_id=user_id, method="POST", route="/r", key="k1", payload={"work_id": 2})
            assert exc_info.value.code == 40901
            with pytest.raises(ApiError) as exc_info:
                await service.begin(user_id=user_id, method="POST", route="/r", key="bad key", payload=payload)
            assert exc_info.value.code == 40001

            # 过期后相同键可重新受理（清理过期占位）
            async with database.session_factory() as session:
                await session.execute(
                    text(
                        "UPDATE idempotency_records SET expires_at = now() - interval '1 minute' "
                        "WHERE idempotency_key = 'k1'"
                    )
                )
                await session.commit()
            assert (
                await service.begin(user_id=user_id, method="POST", route="/r", key="k1", payload={"work_id": 3})
                is None
            )
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_redis_rate_limiter_revocation_tickets_events_and_streams(clean_db, clean_redis, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, clean_redis, tmp_path)
        database = Database(settings.database_url)
        try:
            limiter = RedisRateLimiter(clean_redis)
            first = await limiter.consume("upload:1", 2, 60)
            second = await limiter.consume("upload:1", 2, 60)
            third = await limiter.consume("upload:1", 2, 60)
            assert first.allowed and second.allowed and not third.allowed
            assert third.remaining == 0 and third.reset_after > 0
            peek = await limiter.peek("upload:1", 2, 60)
            assert not peek.allowed

            revocation = RedisRevocationStore(clean_redis)
            await revocation.revoke("jti-1", 30)
            assert await revocation.is_revoked("jti-1")
            assert not await revocation.is_revoked("jti-other")

            ticket_store = RedisTicketStore(clean_redis)
            record = TicketRecord(
                ticket="ticket-1",
                user_id=1,
                channel_type="agent_session",
                resource_id=2,
                expires_at=__import__("time").time() + 60,
            )
            await ticket_store.save(record, 60)
            consumed = await ticket_store.consume("ticket-1")
            assert consumed is not None and consumed.user_id == 1 and consumed.resource_id == 2
            assert await ticket_store.consume("ticket-1") is None
            expired = TicketRecord(
                ticket="ticket-expired",
                user_id=1,
                channel_type="agent_session",
                resource_id=2,
                expires_at=__import__("time").time() - 10,
            )
            await ticket_store.save(expired, 60)
            assert await ticket_store.consume("ticket-expired") is None

            bus = RedisEventBus(clean_redis, max_events=3)
            publisher = WsEventPublisher(bus)
            for index in range(4):
                await publisher.progress(
                    session_id=7,
                    task_id=None,
                    status="active",
                    phase="analyzing",
                    current_step=f"步骤{index}",
                    progress=index / 10,
                )
            events = await bus.read_after("agent:7", 0)
            assert [item["sequence"] for item in events] == [2, 3, 4]
            assert await bus.oldest_sequence("agent:7") == 2
            assert [item["sequence"] for item in await bus.read_after("agent:7", 3)] == [4]

            # Redis Pub/Sub 实时通知
            async with bus.subscribe("agent:8") as stream:
                await publish_snapshot(
                    publisher,
                    ProgressSnapshot(
                        session_id=8,
                        task_id=None,
                        status="active",
                        phase="searching",
                        current_step="实时步骤",
                        progress=0.5,
                    ),
                )
                live = await asyncio.wait_for(stream.__anext__(), timeout=5)
            assert live["type"] == "progress" and live["current_step"] == "实时步骤"

            queue = RedisStreamTaskQueue(clean_redis, stream=STREAM_NAME + ":test", group="test-group")
            await queue.ensure_group()
            message_id = await queue.publish(42)
            entries = await queue.read("consumer-1", block_ms=500, count=10)
            assert any(task_id == 42 for _, task_id in entries)
            for mid, _ in entries:
                await queue.ack(mid)
            assert message_id
            await queue.close()
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_auth_register_login_and_logout_with_real_postgres_and_redis(clean_db, clean_redis, tmp_path):
    async def scenario() -> None:
        settings = integration_settings(clean_db, clean_redis, tmp_path)
        database = Database(settings.database_url)
        try:
            from pydantic import TypeAdapter

            from app.db.auth_store import SqlAlchemyAuthStore
            from app.schemas.auth import LoginRequest, RegisterRequest, RegisterVerificationCodeRequest
            from app.services.auth import AuthService
            from app.services.verification import StubVerificationChannel

            channel = StubVerificationChannel()
            limiter = RedisRateLimiter(clean_redis)
            revocation = RedisRevocationStore(clean_redis)
            service = AuthService(
                settings=settings,
                store=SqlAlchemyAuthStore(database),
                limiter=limiter,
                revocation=revocation,
                verification_channel=channel,
            )
            challenge = await service.send_verification_code(
                RegisterVerificationCodeRequest(target_type="email", target="buyer_it@example.com", purpose="register"),
                client_ip="127.0.0.1",
            )
            challenge_id = challenge.data["challenge_id"]
            code = channel.latest_code(target_type="email", target="buyer_it@example.com", purpose="register")
            assert code is not None
            payload = TypeAdapter(RegisterRequest).validate_python(
                {
                    "role": "buyer",
                    "username": "buyer_it",
                    "password": "Craft2026",
                    "email": "buyer_it@example.com",
                    "challenge_id": challenge_id,
                    "verification_code": code,
                    "buyer_type": "collector",
                    "interested_crafts": ["ceramic"],
                    "company_name": "测试机构",
                    "budget_range": "5000-12000",
                    "bio": None,
                }
            )
            registered = await service.register(payload, client_ip="127.0.0.1", user_agent="pytest")
            assert registered.data["user"]["username"] == "buyer_it"
            access_token = registered.data["access_token"]
            principal = await service.authenticate(access_token)
            assert principal.user.username == "buyer_it"

            logged_out = await service.logout(principal, registered.refresh_token)
            assert logged_out is None
            with pytest.raises(ApiError) as exc_info:
                await service.authenticate(access_token)
            assert exc_info.value.code == 40102

            login = await service.login(
                LoginRequest(identifier="buyer_it@example.com", password="Craft2026"),
                client_ip="127.0.0.1",
                user_agent="pytest",
            )
            assert login.data["user"]["username"] == "buyer_it"
            refreshed = await service.refresh(login.refresh_token, client_ip="127.0.0.1")
            assert refreshed.data["access_token"] != login.data["access_token"]
        finally:
            await database.dispose()

    asyncio.run(scenario())
