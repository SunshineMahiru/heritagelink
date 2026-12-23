"""发布管理模块测试（P3-10）：草稿生命周期、版本校验、站内/外部发布与幂等接口。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.auth import get_current_principal
from app.api.publish import get_publish_service
from app.core.config import Settings
from app.core.errors import ApiError
from app.main import create_app
from app.schemas.publish import (
    DraftCreateRequest,
    DraftRejectRequest,
    DraftUpdateRequest,
    GenerateCopyRequest,
    PublishConfirmRequest,
)
from app.services.publish import CopyDraftRecord, PublishRecordData, PublishService, content_hash
from app.services.works import WorkRecord

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def _principal(role: str = "inheritor", user_id: int = 1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


class InMemoryPublishStore:
    def __init__(self) -> None:
        self.profiles = {1: (10, True), 2: (20, True), 3: (30, False)}
        self.works = {
            1: WorkRecord(
                id=1,
                inheritor_id=10,
                inheritor_user_id=1,
                title="青花缠枝莲纹梅瓶",
                craft_type="ceramic",
                sub_type="blue_and_white",
                status="matched",
                display_name="张三",
                is_certified=True,
            ),
            2: WorkRecord(
                id=2,
                inheritor_id=10,
                inheritor_user_id=1,
                title="粉彩花鸟瓶",
                craft_type="ceramic",
                sub_type="famille_rose",
                status="analyzed",
                display_name="张三",
                is_certified=True,
            ),
            3: WorkRecord(
                id=3,
                inheritor_id=20,
                inheritor_user_id=2,
                title="苏绣双面猫",
                craft_type="embroidery",
                sub_type="su_xiu",
                status="matched",
                display_name="李四",
                is_certified=True,
            ),
        }
        self.drafts: dict[int, CopyDraftRecord] = {}
        self.records: dict[int, PublishRecordData] = {}
        self._draft_id = 1
        self._record_id = 1

    async def get_inheritor_profile(self, user_id: int):
        return self.profiles.get(user_id)

    async def get_work(self, work_id: int):
        return self.works.get(work_id)

    async def create_draft(self, record: CopyDraftRecord, *, now: datetime):
        saved = replace(record, id=self._draft_id, created_at=now, updated_at=now)
        self._draft_id += 1
        self.drafts[saved.id] = saved
        return saved

    async def get_draft(self, draft_id: int):
        return self.drafts.get(draft_id)

    async def update_draft(self, *, draft_id: int, expected_version: int, changes: dict, now: datetime):
        draft = self.drafts[draft_id]
        if draft.version != expected_version:
            raise ApiError(409, 40903, "草稿状态或版本冲突")
        updated = replace(draft, **changes, version=draft.version + 1, updated_at=now)
        self.drafts[draft_id] = updated
        return updated

    async def list_drafts(self, query: dict):
        items = []
        for draft in self.drafts.values():
            work = self.works[draft.work_id]
            if query.get("owner_user_id") is not None and work.inheritor_user_id != query["owner_user_id"]:
                continue
            if query.get("work_id") is not None and draft.work_id != query["work_id"]:
                continue
            if query.get("content_type") and draft.content_type != query["content_type"]:
                continue
            if query.get("status") and draft.status != query["status"]:
                continue
            items.append(draft)
        if query["sort"] == "updated_at_desc":
            items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        else:
            items.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        total = len(items)
        start = (query["page"] - 1) * query["page_size"]
        return items[start : start + query["page_size"]], total

    async def confirm_publish(
        self,
        *,
        draft_id: int,
        expected_draft_version: int,
        draft_changes: dict,
        record: PublishRecordData,
        work_update: dict | None,
        now: datetime,
    ):
        draft = self.drafts[draft_id]
        if draft.version != expected_draft_version:
            raise ApiError(409, 40903, "草稿内容已变化")
        if work_update is not None:
            work = self.works[record.work_id]
            if work.status != work_update["expected_status"]:
                raise ApiError(409, 40903, "作品当前状态不允许发布")
            self.works[record.work_id] = replace(
                work,
                status=work_update["new_status"],
                review_status=work_update["review_status"],
                published_at=work_update["published_at"],
                version=work.version + 1,
            )
        updated_draft = replace(draft, **draft_changes, version=draft.version + 1, updated_at=now)
        self.drafts[draft_id] = updated_draft
        saved_record = replace(record, id=self._record_id, created_at=now, updated_at=now)
        self._record_id += 1
        self.records[saved_record.id] = saved_record
        return updated_draft, saved_record

    async def list_publish_records(self, query: dict):
        items = []
        for record in self.records.values():
            work = self.works[record.work_id]
            if query.get("owner_user_id") is not None and work.inheritor_user_id != query["owner_user_id"]:
                continue
            if query.get("work_id") is not None and record.work_id != query["work_id"]:
                continue
            if query.get("platform") and record.platform != query["platform"]:
                continue
            if query.get("status") and record.status != query["status"]:
                continue
            items.append(record)
        items.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        total = len(items)
        start = (query["page"] - 1) * query["page_size"]
        return items[start : start + query["page_size"]], total


class FakeStarter:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def start_copywriting_session(self, principal, *, work_id: int, versions: list[str], instructions):
        self.calls.append((principal.user.id, work_id, versions, instructions))
        return {"session_id": 88, "status": "active", "phase": "copywriting"}


def _draft_payload(**overrides):
    payload = {
        "work_id": 1,
        "content_type": "ecommerce",
        "title": "青花梅瓶",
        "content": "景德镇手工绘制青花缠枝莲纹。",
        "tone": "plain",
    }
    payload.update(overrides)
    return DraftCreateRequest(**payload)


def _confirm_payload(draft, **overrides):
    payload = {
        "work_id": 1,
        "draft_id": draft["draft_id"],
        "expected_draft_version": draft["version"],
        "platform": "heritage_link",
        "title": draft["title"],
        "content": draft["content"],
    }
    payload.update(overrides)
    return PublishConfirmRequest(**payload)


def test_generate_copy_requires_matched_owner_and_starts_session() -> None:
    store = InMemoryPublishStore()
    starter = FakeStarter()
    service = PublishService(store, session_starter=starter, clock=lambda: NOW)

    result = asyncio.run(service.generate_copy(_principal(), GenerateCopyRequest(work_id=1)))
    assert result == {
        "session_id": 88,
        "work_id": 1,
        "status": "active",
        "phase": "copywriting",
        "requested_versions": ["ecommerce", "social", "exhibition"],
    }
    assert starter.calls[0][2] == ["ecommerce", "social", "exhibition"]

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.generate_copy(_principal(), GenerateCopyRequest(work_id=2)))
    assert exc_info.value.code == 40903

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.generate_copy(_principal(user_id=2), GenerateCopyRequest(work_id=1)))
    assert exc_info.value.code == 40303

    with pytest.raises(ValidationError):
        GenerateCopyRequest(work_id=1, versions=["social"])


def test_draft_lifecycle_versioning_and_reject() -> None:
    store = InMemoryPublishStore()
    service = PublishService(store, clock=lambda: NOW)
    created = asyncio.run(service.create_draft(_principal(), _draft_payload()))
    assert created["status"] == "draft" and created["source"] == "manual"
    assert created["review_status"] == "not_required"
    assert created["version"] == 1
    assert created["word_count"] == len("景德镇手工绘制青花缠枝莲纹。")

    updated = asyncio.run(
        service.update_draft(
            _principal(),
            created["draft_id"],
            DraftUpdateRequest(title="新标题", content="修改后的正文", tone=None, version=1),
        )
    )
    assert updated["version"] == 2 and updated["title"] == "新标题" and updated["tone"] is None
    assert updated["status"] == "draft"

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.update_draft(_principal(), created["draft_id"], DraftUpdateRequest(content="并发修改", version=1))
        )
    assert exc_info.value.code == 40903

    rejected = asyncio.run(
        service.reject_draft(
            _principal(), created["draft_id"], DraftRejectRequest(reason="不准备发布", expected_status="draft")
        )
    )
    assert rejected["draft"]["status"] == "rejected"
    assert store.drafts[created["draft_id"]].reject_reason == "不准备发布"
    assert rejected["work_status"] == "matched"
    assert rejected["publish_record_created"] is False
    assert store.records == {}

    # 重复拒绝由状态与版本条件处理
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.reject_draft(
                _principal(), created["draft_id"], DraftRejectRequest(reason=None, expected_status="draft")
            )
        )
    assert exc_info.value.code == 40903

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_draft(_principal(), _draft_payload(work_id=2)))
    assert exc_info.value.code == 40903


def test_confirm_heritage_link_publish_updates_work_and_records() -> None:
    store = InMemoryPublishStore()
    service = PublishService(store, app_base_url="http://localhost:8000", clock=lambda: NOW)
    draft = asyncio.run(service.create_draft(_principal(), _draft_payload()))
    payload = _confirm_payload(draft, title="最终标题", content="最终确认文案，用于站内发布。")

    record = asyncio.run(service.confirm_publish(_principal(), payload))
    assert record["publish_record_id"] == 1
    assert record["work_id"] == 1 and record["draft_id"] == draft["draft_id"]
    assert record["platform"] == "heritage_link"
    assert record["status"] == "published" and record["review_status"] == "not_required"
    assert record["confirmed_by"] == 1
    assert record["published_url"] == "http://localhost:8000/works/1"
    assert record["copy_text"] is None and record["external_action"] is None
    assert record["published_at"] == "2026-12-22T12:00:00Z"

    assert store.works[1].status == "published"
    stored_draft = store.drafts[draft["draft_id"]]
    assert stored_draft.status == "published"
    assert stored_draft.version == draft["version"] + 1
    assert stored_draft.title == "最终标题"
    stored_record = store.records[1]
    assert stored_record.content_hash == content_hash("最终标题", "最终确认文案，用于站内发布。")

    # 重复确认（不同幂等键）必须冲突
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.confirm_publish(_principal(), payload))
    assert exc_info.value.code == 40903

    listed = asyncio.run(service.list_records(_principal()))
    assert listed["items"][0]["publish_record_id"] == 1


def test_confirm_external_manual_does_not_change_work_status() -> None:
    store = InMemoryPublishStore()
    service = PublishService(store, clock=lambda: NOW)
    draft = asyncio.run(service.create_draft(_principal(), _draft_payload()))
    record = asyncio.run(service.confirm_publish(_principal(), _confirm_payload(draft, platform="external_manual")))
    assert record["status"] == "approved"
    assert record["published_url"] is None
    assert record["external_action"] == "manual_copy"
    assert record["copy_text"] == f"{draft['title']}\n\n{draft['content']}"
    assert record["published_at"] is None
    assert store.works[1].status == "matched"
    assert store.drafts[draft["draft_id"]].status == "approved"


def test_confirm_rejects_stale_version_and_foreign_draft() -> None:
    store = InMemoryPublishStore()
    service = PublishService(store, clock=lambda: NOW)
    draft = asyncio.run(service.create_draft(_principal(), _draft_payload()))
    stale = _confirm_payload(draft, expected_draft_version=draft["version"] + 1)
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.confirm_publish(_principal(), stale))
    assert exc_info.value.code == 40903

    foreign_draft = asyncio.run(service.create_draft(_principal(user_id=2), _draft_payload(work_id=3)))
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.confirm_publish(
                _principal(), _confirm_payload(draft, draft_id=foreign_draft["draft_id"], work_id=1)
            )
        )
    assert exc_info.value.code == 40903

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.get_draft(_principal(user_id=2), draft["draft_id"]))
    assert exc_info.value.code == 40303

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.list_drafts(_principal(role="buyer")))
    assert exc_info.value.code == 40301


def test_publish_api_draft_and_idempotent_confirm() -> None:
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key="test-secret")
    app = create_app(settings)
    store = InMemoryPublishStore()
    service = PublishService(store, app_base_url="http://localhost:8000", clock=lambda: NOW)
    app.dependency_overrides[get_publish_service] = lambda: service
    app.dependency_overrides[get_current_principal] = lambda: _principal()
    client = TestClient(app)

    missing_key = client.post("/api/v1/publish/drafts", json=_draft_payload().model_dump())
    assert missing_key.status_code == 400 and missing_key.json()["code"] == 40001

    headers = {"Idempotency-Key": "draft-key-1"}
    created = client.post("/api/v1/publish/drafts", json=_draft_payload().model_dump(), headers=headers)
    assert created.status_code == 201, created.text
    draft = created.json()["data"]
    replay = client.post("/api/v1/publish/drafts", json=_draft_payload().model_dump(), headers=headers)
    assert replay.status_code == 201 and replay.json()["data"]["draft_id"] == draft["draft_id"]

    confirm_headers = {"Idempotency-Key": "confirm-key-1"}
    confirm_body = _confirm_payload(draft).model_dump()
    confirmed = client.post("/api/v1/publish/confirm", json=confirm_body, headers=confirm_headers)
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["data"]["status"] == "published"
    replayed = client.post("/api/v1/publish/confirm", json=confirm_body, headers=confirm_headers)
    assert replayed.status_code == 201 and replayed.json()["data"]["publish_record_id"] == 1

    records = client.get("/api/v1/publish/records", params={"work_id": 1})
    assert records.status_code == 200 and records.json()["data"]["total"] == 1
    draft_detail = client.get(f"/api/v1/publish/drafts/{draft['draft_id']}")
    assert draft_detail.status_code == 200 and draft_detail.json()["data"]["status"] == "published"
