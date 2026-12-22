"""作品管理模块测试（P3-03）：状态机、版本冲突、可见性、幂等创建。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_current_principal
from app.api.works import get_optional_principal, get_works_service
from app.core.errors import ApiError
from app.main import create_app
from app.schemas.works import WorkCreateRequest, WorkUnpublishRequest, WorkUpdateRequest
from app.services.works import WorkImageRecord, WorkRecord, WorksService

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


def _principal(role: str = "inheritor", user_id: int = 1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


class InMemoryWorksStore:
    def __init__(self) -> None:
        self.profiles: dict[int, tuple[int, bool]] = {1: (100, True), 2: (200, True)}
        self.works: dict[int, WorkRecord] = {}
        self.images: dict[int, WorkImageRecord] = {
            1: WorkImageRecord(id=1, owner_user_id=1, original_url="/u/1.jpg", width=800, height=800, file_size=1000),
            2: WorkImageRecord(id=2, owner_user_id=1, original_url="/u/2.jpg", width=800, height=800, file_size=1000),
            3: WorkImageRecord(id=3, owner_user_id=2, original_url="/u/3.jpg", width=800, height=800, file_size=1000),
            4: WorkImageRecord(
                id=4,
                owner_user_id=1,
                original_url="/u/4.jpg",
                purpose="certification",
                width=800,
                height=800,
                file_size=10,
            ),
            5: WorkImageRecord(id=5, owner_user_id=1, original_url="/u/5.jpg", width=800, height=800, file_size=1000),
        }
        self._next_id = 1

    async def get_inheritor_profile(self, user_id: int):
        return self.profiles.get(user_id)

    async def get_work(self, work_id: int):
        return self.works.get(work_id)

    async def images_for_work(self, work_id: int):
        return sorted(
            [image for image in self.images.values() if image.work_id == work_id],
            key=lambda item: item.sort_order,
        )

    async def images_by_ids(self, image_ids: list[int]):
        return [self.images[image_id] for image_id in image_ids if image_id in self.images]

    async def create_work(
        self, *, inheritor_id, owner_user_id, title, description, craft_type, sub_type, style_tags, image_ids
    ):
        work_id = self._next_id
        self._next_id += 1
        for index, image_id in enumerate(image_ids):
            self.images[image_id] = replace(
                self.images[image_id], work_id=work_id, sort_order=index, is_primary=index == 0
            )
        record = WorkRecord(
            id=work_id,
            inheritor_id=inheritor_id,
            inheritor_user_id=owner_user_id,
            title=title,
            description=description,
            craft_type=craft_type,
            sub_type=sub_type,
            style_tags=style_tags,
            created_at=NOW,
            updated_at=NOW,
            display_name="张三",
            is_certified=True,
        )
        self.works[work_id] = record
        return record

    async def update_work(self, *, work_id, expected_version, changes, image_ids, owner_user_id):
        record = self.works[work_id]
        if record.version != expected_version:
            raise ApiError(409, 40903, "作品已被修改")
        if image_ids is not None:
            for image in self.images.values():
                if image.work_id == work_id:
                    self.images[image.id] = replace(image, work_id=None, sort_order=0, is_primary=False)
            for index, image_id in enumerate(image_ids):
                self.images[image_id] = replace(
                    self.images[image_id], work_id=work_id, sort_order=index, is_primary=index == 0
                )
        updated = replace(record, **changes, version=record.version + 1, updated_at=NOW)
        self.works[work_id] = updated
        return updated

    async def soft_delete(self, work_id: int):
        self.works[work_id] = replace(self.works[work_id], deleted_at=NOW)

    async def transition_status(self, *, work_id, expected_status, new_status, fields=None):
        record = self.works[work_id]
        if record.status != expected_status:
            raise ApiError(409, 40903, "作品状态冲突")
        updated = replace(record, status=new_status, **(fields or {}))
        self.works[work_id] = updated
        return updated

    async def list_works(self, query):
        items = [work for work in self.works.values() if work.deleted_at is None]
        if query.get("public_only"):
            items = [work for work in items if work.status == "published" and work.review_status == "not_required"]
        if query.get("owner_user_id") is not None:
            items = [work for work in items if work.inheritor_user_id == query["owner_user_id"]]
        if query.get("keyword"):
            keyword = query["keyword"]
            items = [work for work in items if keyword in work.title]
        if query.get("craft_type"):
            items = [work for work in items if work.craft_type == query["craft_type"]]
        if query.get("status"):
            items = [work for work in items if work.status == query["status"]]
        items.sort(key=lambda work: work.id, reverse=query["sort"] == "created_at_desc")
        total = len(items)
        start = (query["page"] - 1) * query["page_size"]
        return items[start : start + query["page_size"]], total

    async def images_for_works(self, work_ids):
        return {work_id: await self.images_for_work(work_id) for work_id in work_ids}


def _service() -> tuple[WorksService, InMemoryWorksStore]:
    store = InMemoryWorksStore()
    return WorksService(store, clock=lambda: NOW), store


def _create_payload(**overrides):
    payload = {
        "title": "青花缠枝莲纹梅瓶",
        "description": "景德镇手工拉坯",
        "craft_type": "ceramic",
        "sub_type": "blue_and_white",
        "style_tags": ["traditional_pattern"],
        "image_ids": [1, 2],
    }
    payload.update(overrides)
    return WorkCreateRequest(**payload)


def test_create_work_and_serialization() -> None:
    service, store = _service()
    record, images = __import__("asyncio").run(service.create(_principal(), _create_payload()))
    assert record.status == "draft"
    assert record.version == 1
    assert record.inheritor_id == 100
    assert [image.id for image in images] == [1, 2]
    assert images[0].is_primary is True and images[1].is_primary is False
    assert store.works[1].inheritor_user_id == 1


def test_create_work_rejects_foreign_or_cross_purpose_image() -> None:
    service, _ = _service()
    with pytest.raises(ApiError) as exc_info:
        __import__("asyncio").run(service.create(_principal(), _create_payload(image_ids=[1, 3])))
    assert exc_info.value.code == 40001
    assert exc_info.value.errors[0]["field"] == "body.image_ids[1]"

    with pytest.raises(ApiError) as exc_info:
        __import__("asyncio").run(service.create(_principal(), _create_payload(image_ids=[4])))
    assert exc_info.value.errors[0]["code"] == "image_purpose_mismatch"


def test_schema_validation_rules() -> None:
    with pytest.raises(ValueError):
        _create_payload(title="  ")
    with pytest.raises(ValueError):
        _create_payload(sub_type="su_xiu")
    with pytest.raises(ValueError):
        _create_payload(style_tags=["realistic_delicate"])
    with pytest.raises(ValueError):
        _create_payload(image_ids=[1, 1])
    with pytest.raises(ValueError):
        WorkUpdateRequest(version=1)


def test_update_work_state_machine_version_and_analysis_invalidation() -> None:
    service, store = _service()
    import asyncio

    record, _ = asyncio.run(service.create(_principal(), _create_payload()))
    updated, _ = asyncio.run(service.update(_principal(), record.id, WorkUpdateRequest(title="新标题", version=1)))
    assert updated.title == "新标题"
    assert updated.version == 2
    assert updated.status == "draft"

    # 旧版本再次提交 → 40903
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.update(_principal(), record.id, WorkUpdateRequest(title="旧版本", version=1)))
    assert exc_info.value.code == 40903

    # 非所有者 → 40303
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.update(_principal(user_id=2), record.id, WorkUpdateRequest(title="越权", version=2)))
    assert exc_info.value.code == 40303

    # 已设置为 analyzed 后：改变主图会回退 draft 并失效分析
    store.works[record.id] = replace(store.works[record.id], status="analyzed", version=3)
    updated, images = asyncio.run(
        service.update(_principal(), record.id, WorkUpdateRequest(image_ids=[2, 1], version=3))
    )
    assert updated.status == "draft"
    assert updated.version == 4
    assert next(image for image in images if image.is_primary).id == 2

    # 已发布作品不可编辑
    store.works[record.id] = replace(store.works[record.id], status="published", version=5)
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.update(_principal(), record.id, WorkUpdateRequest(title="改", version=5)))
    assert exc_info.value.code == 40903


def test_delete_and_unpublish_rules() -> None:
    service, store = _service()
    import asyncio

    record, _ = asyncio.run(service.create(_principal(), _create_payload()))
    asyncio.run(service.delete(_principal(), record.id))
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.get_detail(_principal(), record.id))
    assert exc_info.value.code == 40401

    record2, _ = asyncio.run(service.create(_principal(), _create_payload(image_ids=[5])))
    store.works[record2.id] = replace(store.works[record2.id], status="published")
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.delete(_principal(), record2.id))
    assert exc_info.value.code == 40903

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(
            service.unpublish(
                _principal("admin", 99),
                record2.id,
                WorkUnpublishRequest(reason=None, expected_status="published"),
            )
        )
    assert exc_info.value.code == 40001

    archived, _ = asyncio.run(
        service.unpublish(
            _principal(), record2.id, WorkUnpublishRequest(reason="主动下架", expected_status="published")
        )
    )
    assert archived.status == "archived"
    assert archived.archived_at == NOW


def test_public_visibility_and_list() -> None:
    service, store = _service()
    import asyncio

    draft, _ = asyncio.run(service.create(_principal(), _create_payload()))
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.get_detail(None, draft.id))
    assert exc_info.value.code == 40401
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.get_detail(_principal("buyer", 3), draft.id))
    assert exc_info.value.code == 40401
    detail, _ = asyncio.run(service.get_detail(_principal(), draft.id))
    assert detail.id == draft.id

    public_page = asyncio.run(service.list_public(keyword="青花"))
    assert public_page["total"] == 0
    store.works[draft.id] = replace(
        store.works[draft.id], status="published", price_min=Decimal("100.00"), price_max=Decimal("200.00")
    )
    public_page = asyncio.run(service.list_public(keyword="青花"))
    assert public_page["total"] == 1
    assert public_page["items"][0]["price_min"] == "100.00"
    assert public_page["items"][0]["primary_image"]["image_id"] == 1
    assert public_page["items"][0]["inheritor"]["display_name"] == "张三"

    mine = asyncio.run(service.list_mine(_principal(), status="published"))
    assert mine["total"] == 1
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.list_mine(_principal("buyer", 3)))
    assert exc_info.value.code == 40301


def test_works_api_idempotent_create_and_detail() -> None:
    service, _ = _service()
    app = create_app()
    app.dependency_overrides[get_works_service] = lambda: service
    app.dependency_overrides[get_current_principal] = lambda: _principal()
    app.dependency_overrides[get_optional_principal] = lambda: _principal()
    client = TestClient(app)
    payload = _create_payload().model_dump(mode="json")

    missing_key = client.post("/api/v1/works", json=payload)
    assert missing_key.status_code == 400
    assert missing_key.json()["code"] == 40001

    first = client.post("/api/v1/works", json=payload, headers={"Idempotency-Key": "work-create-1"})
    assert first.status_code == 201, first.text
    data = first.json()["data"]
    assert data["id"] == 1 and data["version"] == 1
    assert len(data["images"]) == 2

    # 重放不新建作品
    replay = client.post("/api/v1/works", json=payload, headers={"Idempotency-Key": "work-create-1"})
    assert replay.status_code == 201
    assert replay.json()["data"]["id"] == 1

    conflict = client.post(
        "/api/v1/works", json={**payload, "title": "另一个"}, headers={"Idempotency-Key": "work-create-1"}
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == 40901

    detail = client.get("/api/v1/works/1")
    assert detail.status_code == 200
    assert detail.json()["data"]["title"] == "青花缠枝莲纹梅瓶"
