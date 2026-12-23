"""真实 PostgreSQL 集成测试：对接意向、回复、通知与状态流转（P3-29）。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.core.errors import ApiError
from app.db.intention_store import SqlAlchemyIntentionStore
from app.db.notification_store import SqlAlchemyNotificationStore
from app.db.session import Database
from app.schemas.intention import (
    IntentionCreateRequest,
    IntentionReplyCreateRequest,
    IntentionStatusUpdateRequest,
)
from app.services.intentions import IntentionService
from app.services.notifications import NotificationService
from tests.integration.helpers import integration_settings, seed_buyer, seed_inheritor, seed_work

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _principal(user_id: int, role: str = "buyer"):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _payload(**overrides) -> IntentionCreateRequest:
    payload = {
        "message": "希望采购用于文创联名开发",
        "contact_method": "phone",
        "contact_value": "13800138000",
        "quantity": 2,
        "intended_price": "2680.00",
        "expected_delivery_at": "2026-12-30",
    }
    payload.update(overrides)
    return IntentionCreateRequest(**payload)


def test_intention_and_notification_sql_transaction(clean_db, tmp_path) -> None:
    async def scenario() -> None:
        settings = integration_settings(clean_db, None, tmp_path)
        database = Database(settings.database_url)
        try:
            inheritor_user, profile_id = await seed_inheritor(database)
            buyer_user = await seed_buyer(database, username="buyer_sql")
            work_id, _ = await seed_work(
                database, profile_id=profile_id, owner_user_id=inheritor_user, status="published"
            )
            second_work, _ = await seed_work(
                database,
                profile_id=profile_id,
                owner_user_id=inheritor_user,
                status="published",
                title="第二件作品",
            )
            async with database.session_factory() as session:
                buyer_profile_id = int(
                    (
                        await session.execute(
                            text("SELECT id FROM buyer_profiles WHERE user_id = :user_id"),
                            {"user_id": buyer_user},
                        )
                    ).scalar_one()
                )
                match_id = int(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO market_matches "
                                "(work_id, buyer_id, match_score, match_reason, algorithm_version, data_deadline) "
                                "VALUES (:work_id, :buyer_id, 0.9, '测试匹配', 'match-v1', :deadline) RETURNING id"
                            ),
                            {"work_id": second_work, "buyer_id": buyer_profile_id, "deadline": NOW.date()},
                        )
                    ).scalar_one()
                )
                await session.commit()

            service = IntentionService(SqlAlchemyIntentionStore(database), clock=lambda: NOW)
            buyer = _principal(buyer_user, "buyer")
            inheritor = _principal(inheritor_user, "inheritor")
            notification_service = NotificationService(SqlAlchemyNotificationStore(database), clock=lambda: NOW)

            created = await service.create_from_work(buyer, work_id, _payload())
            assert created["status"] == "pending" and created["work"]["id"] == work_id
            assert created["buyer"]["buyer_id"] == buyer_profile_id
            assert created["buyer"]["company_name"] == "测试收藏机构"
            assert created["inheritor"]["inheritor_id"] == profile_id
            assert created["inheritor"]["display_name"] == "张三"
            assert created["intended_price"] == "2680.00"
            asserted_id = created["intention_id"]

            # Unique 约束冲突在同事务回滚后映射为 40902
            with pytest.raises(ApiError) as exc_info:
                await service.create_from_work(buyer, work_id, _payload())
            assert exc_info.value.code == 40902

            matched = await service.create_from_match(buyer, match_id, _payload(message="基于匹配记录"))
            assert matched["match_id"] == match_id and matched["work_id"] == second_work

            received = await service.list_received(inheritor, sort="created_at_desc")
            assert received["total"] == 2
            assert [item["intention_id"] for item in received["items"]] == [matched["intention_id"], asserted_id]
            assert all(item["replies"] == [] for item in received["items"])
            sent = await service.list_sent(buyer, work_id=work_id)
            assert sent["total"] == 1 and sent["items"][0]["intention_id"] == asserted_id

            reply = await service.add_reply(
                inheritor, asserted_id, IntentionReplyCreateRequest(message="欢迎到工作室看实物")
            )
            assert reply["sender_role"] == "inheritor" and reply["sender_id"] == inheritor_user
            detail = await service.get_detail(buyer, asserted_id)
            assert len(detail["replies"]) == 1
            assert detail["replies"][0]["message"] == "欢迎到工作室看实物"

            before = await notification_service.list_notifications(inheritor)
            assert before["unread_count"] == 2 and before["total"] == 2
            accepted = await service.update_status(
                inheritor,
                asserted_id,
                IntentionStatusUpdateRequest(status="accepted", expected_status="pending"),
            )
            assert accepted["status"] == "accepted"
            with pytest.raises(ApiError) as exc_info:
                await service.update_status(
                    inheritor,
                    asserted_id,
                    IntentionStatusUpdateRequest(status="rejected", expected_status="pending", reason="重复操作"),
                )
            assert exc_info.value.code == 40903

            closed = await service.update_status(
                inheritor,
                asserted_id,
                IntentionStatusUpdateRequest(status="closed", expected_status="accepted", result="已线下完成定制合作"),
            )
            assert closed["status"] == "closed" and closed["closed_at"] is not None

            buyer_notifications = await notification_service.list_notifications(buyer)
            assert buyer_notifications["unread_count"] == 3
            titles = [item["title"] for item in buyer_notifications["items"]]
            assert titles == ["对接意向已关闭", "对接意向已接受", "收到新的对接回复"]
            first_notification = buyer_notifications["items"][0]["notification_id"]
            read = await notification_service.mark_read(buyer, first_notification)
            assert read["is_read"] is True and read["read_at"] is not None
            unread_only = await notification_service.list_notifications(buyer, is_read="false")
            assert unread_only["unread_count"] == 2 and unread_only["total"] == 2

            # 数据库持久化核对：事务内通知条数与状态
            async with database.session_factory() as session:
                counts = (
                    (
                        await session.execute(
                            text(
                                "SELECT (SELECT COUNT(*) FROM connection_intentions) AS intentions, "
                                "(SELECT COUNT(*) FROM intention_replies) AS replies, "
                                "(SELECT COUNT(*) FROM notifications) AS notifications"
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
                assert counts["intentions"] == 2 and counts["replies"] == 1 and counts["notifications"] == 5
                row = (
                    (
                        await session.execute(
                            text(
                                "SELECT status, reject_reason, result, closed_at FROM connection_intentions "
                                "WHERE id = :intention_id"
                            ),
                            {"intention_id": asserted_id},
                        )
                    )
                    .mappings()
                    .one()
                )
                assert row["status"] == "closed" and row["result"] == "已线下完成定制合作"
                assert row["closed_at"] is not None and row["reject_reason"] is None
        finally:
            await database.dispose()

    asyncio.run(scenario())
