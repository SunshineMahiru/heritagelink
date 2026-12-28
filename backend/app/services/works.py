"""作品管理领域服务（P3-03，接口规范 3.2~3.9）。

- 统一作品状态机：draft / analyzing / analyzed / matched / published / archived；
- 所有归属校验基于认证上下文（inheritior_profiles.user_id → users.id），不接受客户端传入归属；
- 版本号乐观锁防止并发覆盖；显式状态操作校验 expected_status；
- 公开读取只返回 published 且审核通过（P0 免审 not_required 视为通过）的作品。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol

from app.core.errors import ApiError
from app.core.permissions import is_public_work, require_inheritor, require_owner, require_role
from app.core.rate_limit import RateLimiter
from app.schemas.works import (
    CRAFT_SUB_TYPES,
    DELETABLE_STATUSES,
    EDITABLE_STATUSES,
    STYLE_TAGS,
    WORK_STATUSES,
    WorkCreateRequest,
    WorkUnpublishRequest,
    WorkUpdateRequest,
)

PUBLIC_SORTS = {
    "created_at_desc": "created_at DESC, id DESC",
    "price_asc": "COALESCE(price_min, price_max) ASC NULLS LAST, id DESC",
    "price_desc": "COALESCE(price_min, price_max) DESC NULLS LAST, id DESC",
    "view_count_desc": "view_count DESC, id DESC",
    "like_count_desc": "like_count DESC, id DESC",
}
MINE_SORTS = {
    **PUBLIC_SORTS,
    "updated_at_desc": "updated_at DESC, id DESC",
}
CREATE_WORK_HOURLY_LIMIT = 20
CREATE_WORK_WINDOW_SECONDS = 3600


def format_decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.01")), "f")


def format_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class WorkImageRecord:
    id: int
    owner_user_id: int
    work_id: int | None = None
    purpose: str = "work"
    original_url: str = ""
    thumbnail_url: str | None = None
    sort_order: int = 0
    is_primary: bool = False
    width: int | None = None
    height: int | None = None
    file_size: int | None = None
    sha256: str | None = None
    expires_at: datetime | None = None


@dataclass
class WorkRecord:
    id: int
    inheritor_id: int
    inheritor_user_id: int
    title: str
    craft_type: str
    sub_type: str | None = None
    description: str | None = None
    style_tags: list[str] = field(default_factory=list)
    status: str = "draft"
    review_status: str = "not_required"
    price_min: Decimal | None = None
    price_max: Decimal | None = None
    price: Decimal | None = None
    view_count: int = 0
    like_count: int = 0
    favorite_count: int = 0
    version: int = 1
    published_at: datetime | None = None
    archived_at: datetime | None = None
    deleted_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    display_name: str = ""
    avatar_url: str | None = None
    is_certified: bool = False


UrlSigner = Callable[[str | None], str | None]


def serialize_image(image: WorkImageRecord, url_signer: UrlSigner | None = None) -> dict[str, Any]:
    original_url = url_signer(image.original_url) if url_signer else image.original_url
    thumbnail_url = url_signer(image.thumbnail_url) if url_signer else image.thumbnail_url
    return {
        "image_id": image.id,
        "original_url": original_url,
        "thumbnail_url": thumbnail_url,
        "sort_order": image.sort_order,
        "is_primary": image.is_primary,
        "width": image.width,
        "height": image.height,
        "file_size": image.file_size,
    }


def serialize_work(
    record: WorkRecord,
    images: list[WorkImageRecord] | None = None,
    *,
    detail: bool = False,
    url_signer: UrlSigner | None = None,
) -> dict[str, Any]:
    """按 WorkListItem / WorkDetail 口径序列化（不含联系方式与内部提示词）。"""

    work_images = sorted(images or [], key=lambda item: item.sort_order)
    primary = next((item for item in work_images if item.is_primary), None)
    payload: dict[str, Any] = {
        "id": record.id,
        "title": record.title,
        "craft_type": record.craft_type,
        "sub_type": record.sub_type,
        "style_tags": list(record.style_tags),
        "status": record.status,
        "review_status": record.review_status,
        "primary_image": serialize_image(primary, url_signer) if primary else None,
        "price_min": format_decimal(record.price_min),
        "price_max": format_decimal(record.price_max),
        "inheritor": {
            "id": record.inheritor_id,
            "display_name": record.display_name,
            "avatar_url": record.avatar_url,
            "is_certified": record.is_certified,
        },
        "view_count": record.view_count,
        "like_count": record.like_count,
        "favorite_count": record.favorite_count,
        "created_at": format_time(record.created_at),
        "updated_at": format_time(record.updated_at),
        "published_at": format_time(record.published_at),
    }
    if detail:
        payload.update(
            {
                "description": record.description,
                "images": [serialize_image(item, url_signer) for item in work_images],
                "analysis_summary": None,
                "version": record.version,
                "archived_at": format_time(record.archived_at),
            }
        )
    return payload


class WorksStore(Protocol):
    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool] | None: ...

    async def get_work(self, work_id: int) -> WorkRecord | None: ...

    async def images_for_work(self, work_id: int) -> list[WorkImageRecord]: ...

    async def images_by_ids(self, image_ids: list[int]) -> list[WorkImageRecord]: ...

    async def create_work(
        self,
        *,
        inheritor_id: int,
        owner_user_id: int,
        title: str,
        description: str | None,
        craft_type: str,
        sub_type: str | None,
        style_tags: list[str],
        image_ids: list[int],
    ) -> WorkRecord: ...

    async def update_work(
        self,
        *,
        work_id: int,
        expected_version: int,
        changes: dict[str, Any],
        image_ids: list[int] | None,
        owner_user_id: int,
    ) -> WorkRecord: ...

    async def soft_delete(self, work_id: int) -> None: ...

    async def transition_status(
        self,
        *,
        work_id: int,
        expected_status: str,
        new_status: str,
        fields: dict[str, Any] | None = None,
    ) -> WorkRecord: ...

    async def list_works(self, query: dict[str, Any]) -> tuple[list[WorkRecord], int]: ...

    async def images_for_works(self, work_ids: list[int]) -> dict[int, list[WorkImageRecord]]: ...

    async def similar_style_works(self, *, owner_user_id: int, work_id: int, limit: int) -> list[dict[str, Any]]: ...


class WorksService:
    """作品创建、编辑、删除、下架、详情与列表查询。"""

    def __init__(
        self,
        store: WorksStore,
        *,
        clock: Any | None = None,
        url_signer: UrlSigner | None = None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._url_signer = url_signer
        self._limiter = limiter

    @property
    def url_signer(self) -> UrlSigner | None:
        return self._url_signer

    async def _require_profile(self, principal: Any) -> tuple[int, bool]:
        require_inheritor(principal)
        profile = await self._store.get_inheritor_profile(principal.user.id)
        if profile is None:
            raise ApiError(403, 40302, "传承人档案不存在或认证状态不满足要求")
        return profile

    async def _validate_upload_images(
        self, image_ids: list[int], owner_user_id: int, *, require_unbound: bool
    ) -> list[WorkImageRecord]:
        records = {item.id: item for item in await self._store.images_by_ids(image_ids)}
        now = self._clock()
        errors: list[dict[str, str]] = []
        for index, image_id in enumerate(image_ids):
            image = records.get(image_id)
            field_name = f"body.image_ids[{index}]"
            if image is None:
                errors.append({"field": field_name, "code": "image_not_owned", "message": "图片不存在或不属于当前用户"})
            elif image.owner_user_id != owner_user_id:
                errors.append({"field": field_name, "code": "image_not_owned", "message": "图片不存在或不属于当前用户"})
            elif image.purpose != "work":
                errors.append({"field": field_name, "code": "image_purpose_mismatch", "message": "图片用途不符"})
            elif require_unbound and image.work_id is not None:
                errors.append({"field": field_name, "code": "image_already_bound", "message": "图片已绑定到其他作品"})
            elif require_unbound and image.expires_at is not None and image.expires_at <= now:
                errors.append({"field": field_name, "code": "image_expired", "message": "临时图片已过期"})
        if errors:
            raise ApiError(400, 40001, "参数校验失败", detail=f"请求包含 {len(errors)} 个字段错误", errors=errors)
        return [records[image_id] for image_id in image_ids]

    async def create(self, principal: Any, payload: WorkCreateRequest) -> tuple[WorkRecord, list[WorkImageRecord]]:
        profile_id, _ = await self._require_profile(principal)
        await self._validate_upload_images(payload.image_ids, principal.user.id, require_unbound=True)
        limit_key = f"works:create:{principal.user.id}"
        if self._limiter is not None:
            preview = await self._limiter.peek(limit_key, CREATE_WORK_HOURLY_LIMIT, CREATE_WORK_WINDOW_SECONDS)
            if not preview.allowed:
                raise ApiError(429, 42901, "创建作品过于频繁，请稍后再试", headers=preview.headers())
        record = await self._store.create_work(
            inheritor_id=profile_id,
            owner_user_id=principal.user.id,
            title=payload.title,
            description=payload.description,
            craft_type=payload.craft_type,
            sub_type=payload.sub_type,
            style_tags=list(payload.style_tags),
            image_ids=list(payload.image_ids),
        )
        if self._limiter is not None:
            await self._limiter.consume(limit_key, CREATE_WORK_HOURLY_LIMIT, CREATE_WORK_WINDOW_SECONDS)
        return record, await self._store.images_for_work(record.id)

    async def similar_style_works(self, principal: Any, work_id: int, *, limit: int = 5) -> dict[str, Any]:
        """基于 work_analysis.style_vector 的真实余弦相似度推荐同传承人相似风格作品。"""

        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        getter = getattr(self._store, "similar_style_works", None)
        rows = await getter(owner_user_id=principal.user.id, work_id=work_id, limit=limit) if callable(getter) else []
        return {
            "work_id": work_id,
            "items": [
                {
                    "work_id": int(item["work_id"]),
                    "title": item["title"],
                    "craft_type": item["craft_type"],
                    "sub_type": item.get("sub_type"),
                    "similarity": round(float(item.get("similarity") or 0.0), 4),
                }
                for item in rows
            ],
            "total": len(rows),
            "algorithm": "style_vector_cosine_v1",
        }

    async def get_detail(self, principal: Any | None, work_id: int) -> tuple[WorkRecord, list[WorkImageRecord]]:
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        is_admin = principal is not None and principal.user.role == "admin"
        is_owner = principal is not None and principal.user.id == work.inheritor_user_id
        if not is_owner and not is_admin and not is_public_work(work.status, work.review_status):
            raise ApiError(404, 40401, "资源不存在")
        images = await self._store.images_for_work(work_id)
        return work, images

    async def update(
        self, principal: Any, work_id: int, payload: WorkUpdateRequest
    ) -> tuple[WorkRecord, list[WorkImageRecord]]:
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        if work.status not in EDITABLE_STATUSES:
            raise ApiError(409, 40903, "当前状态不允许编辑作品")
        if work.version != payload.version:
            raise ApiError(409, 40903, "作品已被修改，请刷新后重试")

        fields = payload.model_fields_set
        craft_type = payload.craft_type if "craft_type" in fields and payload.craft_type else work.craft_type
        invalidates_analysis = False
        changes: dict[str, Any] = {}

        if "title" in fields and payload.title is not None:
            changes["title"] = payload.title
        if "description" in fields:
            changes["description"] = payload.description
        if "craft_type" in fields and payload.craft_type is not None and payload.craft_type != work.craft_type:
            changes["craft_type"] = payload.craft_type
            invalidates_analysis = True
        if "sub_type" in fields:
            sub_type = payload.sub_type
            if sub_type is not None and sub_type not in CRAFT_SUB_TYPES[craft_type]:
                raise ApiError(400, 40001, "子类编码不属于当前工艺")
            if sub_type != work.sub_type:
                changes["sub_type"] = sub_type
                invalidates_analysis = True
            elif "craft_type" in changes:
                changes["sub_type"] = sub_type
        elif "craft_type" in changes:
            if work.sub_type not in CRAFT_SUB_TYPES[craft_type]:
                raise ApiError(400, 40001, "修改工艺类型时必须同时提供匹配的子类")
        if "style_tags" in fields and payload.style_tags is not None:
            unknown = [tag for tag in payload.style_tags if tag not in STYLE_TAGS[craft_type]]
            if unknown:
                raise ApiError(400, 40001, "风格标签不属于当前工艺")
            changes["style_tags"] = list(payload.style_tags)

        image_ids: list[int] | None = None
        if "image_ids" in fields and payload.image_ids is not None:
            await self._validate_upload_images(payload.image_ids, principal.user.id, require_unbound=False)
            images = await self._store.images_for_work(work_id)
            current_primary = next((item.id for item in images if item.is_primary), None)
            if current_primary != payload.image_ids[0]:
                invalidates_analysis = True
            image_ids = list(payload.image_ids)

        if invalidates_analysis:
            changes["status"] = "draft"
        updated = await self._store.update_work(
            work_id=work_id,
            expected_version=payload.version,
            changes=changes,
            image_ids=image_ids,
            owner_user_id=principal.user.id,
        )
        return updated, await self._store.images_for_work(work_id)

    async def delete(self, principal: Any, work_id: int) -> None:
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        if work.status not in DELETABLE_STATUSES:
            raise ApiError(409, 40903, "当前状态不允许删除作品")
        await self._store.soft_delete(work_id)

    async def unpublish(
        self, principal: Any, work_id: int, payload: WorkUnpublishRequest
    ) -> tuple[WorkRecord, list[WorkImageRecord]]:
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        if principal.user.role == "admin" and not payload.reason:
            raise ApiError(400, 40001, "管理员下架必须填写原因")
        if work.status != payload.expected_status:
            raise ApiError(409, 40903, "作品当前状态与预期不一致")
        updated = await self._store.transition_status(
            work_id=work_id,
            expected_status=payload.expected_status,
            new_status="archived",
            fields={"archived_at": self._clock()},
        )
        return updated, await self._store.images_for_work(work_id)

    async def list_public(
        self,
        *,
        keyword: str | None = None,
        craft_type: str | None = None,
        sub_type: str | None = None,
        styles: list[str] | None = None,
        price_min: Decimal | None = None,
        price_max: Decimal | None = None,
        inheritor_id: int | None = None,
        sort: str = "created_at_desc",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        if sort not in PUBLIC_SORTS:
            raise ApiError(400, 40001, "排序参数不合法")
        query = self._common_query(
            keyword=keyword,
            craft_type=craft_type,
            sub_type=sub_type,
            styles=styles,
            price_min=price_min,
            price_max=price_max,
            inheritor_id=inheritor_id,
        )
        query.update({"owner_user_id": None, "public_only": True, "sort": sort, "page": page, "page_size": page_size})
        items, total = await self._store.list_works(query)
        images = await self._store.images_for_works([item.id for item in items])
        return self._page(
            [serialize_work(item, images.get(item.id), url_signer=self._url_signer) for item in items],
            total,
            page,
            page_size,
        )

    async def list_mine(
        self,
        principal: Any,
        *,
        keyword: str | None = None,
        craft_type: str | None = None,
        sub_type: str | None = None,
        styles: list[str] | None = None,
        status: str | None = None,
        review_status: str | None = None,
        sort: str = "created_at_desc",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        require_role(principal, "inheritor")
        if sort not in MINE_SORTS:
            raise ApiError(400, 40001, "排序参数不合法")
        if status is not None and status not in WORK_STATUSES:
            raise ApiError(400, 40001, "作品状态不合法")
        if review_status is not None and review_status not in {"not_required", "pending", "approved", "rejected"}:
            raise ApiError(400, 40001, "审核状态不合法")
        query = self._common_query(
            keyword=keyword, craft_type=craft_type, sub_type=sub_type, styles=styles, price_min=None, price_max=None
        )
        query.update(
            {
                "owner_user_id": principal.user.id,
                "public_only": False,
                "status": status,
                "review_status": review_status,
                "sort": sort,
                "page": page,
                "page_size": page_size,
            }
        )
        items, total = await self._store.list_works(query)
        images = await self._store.images_for_works([item.id for item in items])
        return self._page(
            [serialize_work(item, images.get(item.id), url_signer=self._url_signer) for item in items],
            total,
            page,
            page_size,
        )

    @staticmethod
    def _common_query(
        *,
        keyword: str | None,
        craft_type: str | None,
        sub_type: str | None,
        styles: list[str] | None,
        price_min: Decimal | None,
        price_max: Decimal | None,
        inheritor_id: int | None = None,
    ) -> dict[str, Any]:
        if keyword is not None and not 1 <= len(keyword.strip()) <= 100:
            raise ApiError(400, 40001, "关键词长度须为 1~100 字符")
        if craft_type is not None and craft_type not in CRAFT_SUB_TYPES:
            raise ApiError(400, 40001, "工艺类型编码不合法")
        if sub_type is not None:
            if craft_type is None or sub_type not in CRAFT_SUB_TYPES[craft_type]:
                raise ApiError(400, 40001, "子类编码须与工艺类型一致")
        style_list = list(styles or [])
        if len(style_list) > 5 or len(set(style_list)) != len(style_list):
            raise ApiError(400, 40001, "风格筛选最多 5 项且不得重复")
        if price_min is not None and price_min < 0:
            raise ApiError(400, 40001, "最低价格不能为负数")
        if price_max is not None and price_max < 0:
            raise ApiError(400, 40001, "最高价格不能为负数")
        if price_min is not None and price_max is not None and price_max < price_min:
            raise ApiError(400, 40001, "最高价格不能小于最低价格")
        return {
            "keyword": keyword.strip() if keyword else None,
            "craft_type": craft_type,
            "sub_type": sub_type,
            "styles": style_list,
            "price_min": price_min,
            "price_max": price_max,
            "inheritor_id": inheritor_id,
        }

    @staticmethod
    def _page(items: list[dict[str, Any]], total: int, page: int, page_size: int) -> dict[str, Any]:
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {"items": items, "total": total, "page": page, "page_size": page_size, "total_pages": total_pages}
