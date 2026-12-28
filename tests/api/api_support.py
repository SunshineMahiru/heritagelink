"""接口自动化测试公共夹具（P4-03 接口自动化测试）。

在仓库根目录执行：``pytest tests/api``。

- 认证链路复用后端测试的内存 Store、可推进时钟与请求辅助函数（``tests.auth_fakes`` / ``tests.auth_support``），
  通过 ``get_auth_service`` 依赖覆盖注入，不连接真实数据库；
- 作品、市场、知识库使用本文件内的内存 Store 实现，通过各自路由的依赖覆盖注入；
- 每个用例新建 ``ApiEnv``，用例之间不共享状态；测试账号经真实注册/登录流程取得 Access Token，
  用于验证认证、角色与对象级权限的错误码。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any


from app.api.knowledge import get_knowledge_service
from app.api.market import get_market_service
from app.api.works import get_works_service
from app.core.errors import ApiError
from app.services.knowledge import KnowledgeChunk, KnowledgeService
from app.services.market import (
    BuyerProfileRecord,
    MarketMatchRecord,
    MarketService,
    PricingConfirmationRecord,
    PricingSuggestionRecord,
    SeedRecord,
)
from app.services.works import WorkImageRecord, WorkRecord, WorksService
from tests.auth_support import AuthEnv, register_buyer, register_inheritor

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# 作品内存 Store（与 SqlAlchemyWorksStore 语义一致的最小子集）
# ---------------------------------------------------------------------------
class InMemoryWorksStore:
    def __init__(self) -> None:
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
            6: WorkImageRecord(id=6, owner_user_id=2, original_url="/u/6.jpg", width=800, height=800, file_size=1000),
            7: WorkImageRecord(id=7, owner_user_id=1, original_url="/u/7.jpg", width=800, height=800, file_size=1000),
            8: WorkImageRecord(id=8, owner_user_id=1, original_url="/u/8.jpg", width=800, height=800, file_size=1000),
            9: WorkImageRecord(id=9, owner_user_id=1, original_url="/u/9.jpg", work_id=999),
            10: WorkImageRecord(
                id=10,
                owner_user_id=1,
                original_url="/u/10.jpg",
                expires_at=datetime(2026, 12, 1, tzinfo=UTC),
            ),
        }
        self._next_id = 1

    async def get_inheritor_profile(self, user_id: int) -> tuple[int, bool]:
        return user_id * 100, True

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


# ---------------------------------------------------------------------------
# 市场内存 Store
# ---------------------------------------------------------------------------
def default_seeds() -> list[SeedRecord]:
    """与后端市场测试一致的 6 条静态样本（青花瓷，价格中点 100~600）。"""

    def seed(
        index: int, price: int, *, style: str = "traditional_pattern", sub_type: str = "blue_and_white"
    ) -> SeedRecord:
        return SeedRecord(
            craft_type="ceramic",
            sub_type=sub_type,
            style_tag=style,
            price_min=Decimal(price),
            price_max=Decimal(price),
            channel="auction",
            source_url=f"https://example.com/{index}",
            collected_at=date(2026, 12, 10),
            data_deadline=date(2026, 12, 14),
        )

    return [
        seed(1, 100),
        seed(2, 200),
        seed(3, 300, style="modern_minimalist"),
        seed(4, 400),
        seed(5, 500, style="modern_minimalist"),
        seed(6, 600),
    ]


class InMemoryMarketStore:
    def __init__(
        self,
        seeds: list[SeedRecord] | None = None,
        *,
        work: WorkRecord | None = None,
        has_analysis: bool = True,
        complexity: Decimal | None = Decimal("50"),
        buyers: list[BuyerProfileRecord] | None = None,
    ) -> None:
        self.seeds = seeds if seeds is not None else default_seeds()
        self.work = work or WorkRecord(
            id=1,
            inheritor_id=100,
            inheritor_user_id=1,
            title="青花瓷瓶",
            craft_type="ceramic",
            sub_type="blue_and_white",
            status="analyzed",
        )
        self.has_analysis = has_analysis
        self.complexity = complexity
        # 默认不预插任何匹配记录：匹配列表必须由真实 MarketService 依据启用买家档案生成。
        self.matches: list[MarketMatchRecord] = []
        self.buyers: list[BuyerProfileRecord] = list(buyers or [])
        self.buyer_names: dict[int, str] = {
            buyer.buyer_id: buyer.company_name or f"买家{buyer.buyer_id}" for buyer in self.buyers
        }
        self.pricings: dict[int, PricingSuggestionRecord] = {}
        self.confirmations: dict[int, PricingConfirmationRecord] = {}
        self._next_pricing = 1
        self._next_confirmation = 1

    async def seed_records(self, *, craft_type, sub_type, style_tag, since):
        result = [item for item in self.seeds if item.craft_type == craft_type]
        if sub_type is not None:
            result = [item for item in result if item.sub_type == sub_type]
        if style_tag is not None:
            result = [item for item in result if item.style_tag == style_tag]
        if since is not None:
            result = [item for item in result if item.collected_at >= since]
        return result

    async def get_work(self, work_id):
        return self.work if self.work.id == work_id else None

    async def images_for_work(self, work_id):
        return []

    async def analysis_complexity(self, work_id):
        return self.has_analysis, self.complexity if self.has_analysis else None

    async def list_matches(self, *, work_id, status, min_score, page, page_size):
        items = [item for item in self.matches if item.work_id == work_id]
        if status is not None:
            items = [item for item in items if item.status == status]
        if min_score is not None:
            items = [item for item in items if item.match_score >= min_score]
        items.sort(key=lambda item: (item.match_score, item.match_id), reverse=True)
        start = (page - 1) * page_size
        return items[start : start + page_size], len(items)

    async def list_buyers(self) -> list[BuyerProfileRecord]:
        return list(self.buyers)

    async def upsert_matches(self, *, work_id, entries, algorithm_version, data_deadline) -> list[int]:
        """与 SqlAlchemyMarketStore.upsert_matches 语义一致：按 (work_id, buyer_id) UPSERT，保留原主键与已查看状态。"""

        del algorithm_version  # 内存 Store 不持久化算法版本，仅保留接口一致性
        result: list[int] = []
        for entry in entries:
            buyer_id = int(entry["buyer_id"])
            existing = next(
                (item for item in self.matches if item.work_id == work_id and item.buyer_id == buyer_id),
                None,
            )
            if existing is not None:
                existing.match_score = entry["match_score"]
                existing.match_reason = entry["match_reason"]
                existing.updated_at = NOW
                result.append(existing.match_id)
                continue
            buyer = next((item for item in self.buyers if item.buyer_id == buyer_id), None)
            match_id = max((item.match_id for item in self.matches), default=0) + 1
            self.matches.append(
                MarketMatchRecord(
                    match_id=match_id,
                    work_id=work_id,
                    buyer_id=buyer_id,
                    display_name=self.buyer_names.get(buyer_id, f"买家{buyer_id}"),
                    buyer_type=buyer.buyer_type if buyer is not None else "collector",
                    company_name=buyer.company_name if buyer is not None else None,
                    interested_crafts=list(buyer.interested_crafts) if buyer is not None else [],
                    match_score=entry["match_score"],
                    match_reason=entry["match_reason"],
                    status="pending",
                    created_at=NOW,
                    updated_at=NOW,
                    data_deadline=data_deadline,
                )
            )
            result.append(match_id)
        return result

    async def save_pricing(self, record):
        saved = replace(record, id=self._next_pricing, created_at=NOW)
        self.pricings[saved.id] = saved
        self._next_pricing += 1
        return saved

    async def get_pricing(self, pricing_id):
        return self.pricings.get(pricing_id)

    async def confirm_pricing(self, *, pricing, price_min, price_max, note, confirmed_by, expected_status, now):
        if self.work.status != expected_status:
            raise ApiError(409, 40903, "作品当前状态不允许确认定价")
        confirmation = PricingConfirmationRecord(
            id=self._next_confirmation,
            pricing_id=pricing.id,
            work_id=pricing.work_id,
            price_min=price_min,
            price_max=price_max,
            currency="CNY",
            note=note,
            confirmed_by=confirmed_by,
            confirmed_at=now,
        )
        self._next_confirmation += 1
        self.confirmations[confirmation.id] = confirmation
        self.work = replace(
            self.work,
            status="matched",
            price_min=price_min,
            price_max=price_max,
            price=pricing.suggested_price,
            version=self.work.version + 1,
        )
        return confirmation, self.work


# ---------------------------------------------------------------------------
# 知识库内存 Store
# ---------------------------------------------------------------------------
class InMemoryKnowledgeStore:
    def __init__(self, chunks: list[KnowledgeChunk]) -> None:
        self.chunks = chunks
        self.fail_vector = False

    async def list_chunks(self, *, craft_type, sub_type, doc_type, limit):
        items = [
            chunk
            for chunk in self.chunks
            if (craft_type is None or chunk.craft_type == craft_type)
            and (sub_type is None or chunk.sub_type == sub_type)
            and (doc_type is None or chunk.doc_type == doc_type)
        ]
        return items[:limit]

    async def vector_search(self, *, embedding, craft_type, sub_type, doc_type, top_k, min_similarity=0.0):
        raise RuntimeError("接口自动化用例默认走关键词降级路径")

    async def get_doc(self, doc_id):
        return next((chunk for chunk in self.chunks if chunk.doc_id == doc_id), None)


def _chunk(
    doc_id: int, title: str, content: str, *, craft_type: str = "ceramic", sub_type: str | None = "blue_and_white"
) -> KnowledgeChunk:
    return KnowledgeChunk(
        doc_id=doc_id,
        parent_doc_id=doc_id,
        title=title,
        content=content,
        craft_type=craft_type,
        sub_type=sub_type,
        doc_type="technique",
        source="中国非物质文化遗产网",
        source_url=f"https://example.com/doc/{doc_id}",
        collected_at=NOW,
        chunk_index=0,
    )


def demo_chunks() -> list[KnowledgeChunk]:
    return [
        _chunk(1, "青花瓷分水技法", "青花瓷绘制讲究分水技法，青花发色与钴料纯度有关。" * 5),
        _chunk(2, "粉彩瓷工艺", "粉彩瓷在釉上彩绘，色彩柔和，青花瓷与粉彩瓷常被对比。" * 3, sub_type="famille_rose"),
        _chunk(3, "刺绣针法", "苏绣针法细密，青花瓷纹样也常被刺绣借鉴。", craft_type="embroidery", sub_type="su_xiu"),
        _chunk(4, "无关文档", "这是一篇与检索词完全无关的文字。"),
    ]


def demo_matches() -> list[MarketMatchRecord]:
    return [
        MarketMatchRecord(
            match_id=2,
            work_id=1,
            buyer_id=10,
            display_name="收藏家甲",
            buyer_type="collector",
            company_name=None,
            interested_crafts=["ceramic"],
            match_score=Decimal("0.9000"),
            match_reason="关注该工艺",
            status="pending",
            created_at=NOW,
            updated_at=NOW,
            data_deadline=date(2026, 12, 14),
        ),
        MarketMatchRecord(
            match_id=1,
            work_id=1,
            buyer_id=11,
            display_name="品牌乙",
            buyer_type="brand",
            company_name="青瓷研究所",
            interested_crafts=["ceramic"],
            match_score=Decimal("0.9000"),
            match_reason="关注该工艺",
            status="viewed",
            created_at=NOW,
            updated_at=NOW,
            data_deadline=date(2026, 12, 14),
        ),
    ]


def demo_buyers() -> list[BuyerProfileRecord]:
    """启用中的买家档案：供匹配生成用例走真实 compute_match_score 计算。"""

    return [
        BuyerProfileRecord(
            buyer_id=10,
            buyer_type="collector",
            company_name="收藏家甲",
            interested_crafts=["ceramic"],
            budget_min=Decimal("300"),
            budget_max=Decimal("800"),
        ),
        BuyerProfileRecord(
            buyer_id=11,
            buyer_type="brand",
            company_name="青瓷研究所",
            interested_crafts=["ceramic"],
            budget_min=Decimal("1000"),
            budget_max=Decimal("5000"),
        ),
        BuyerProfileRecord(
            buyer_id=12,
            buyer_type="platform",
            company_name=None,
            interested_crafts=["embroidery"],
            budget_min=Decimal("100"),
            budget_max=Decimal("400"),
        ),
    ]


# ---------------------------------------------------------------------------
# 统一测试环境
# ---------------------------------------------------------------------------
class ApiEnv:
    """一个独立的应用实例：认证复用后端内存环境，其余模块注入本文件的内存 Store。"""

    def __init__(
        self,
        *,
        seeds: list[SeedRecord] | None = None,
        has_analysis: bool = True,
        chunks: list[KnowledgeChunk] | None = None,
        matches: list[MarketMatchRecord] | None = None,
        buyers: list[BuyerProfileRecord] | None = None,
        work: WorkRecord | None = None,
    ) -> None:
        self.auth = AuthEnv()
        self.app = self.auth.app
        self.client = self.auth.client
        self.clock = self.auth.clock
        self.store = self.auth.store
        self.works_store = InMemoryWorksStore()
        self.works_service = WorksService(self.works_store, clock=lambda: NOW)
        self.market_store = InMemoryMarketStore(seeds, has_analysis=has_analysis, work=work, buyers=buyers)
        # 仅显式传入 matches 时才预插匹配记录（分页/筛选专用用例）；默认空表，由服务真实生成。
        self.market_store.matches = list(matches) if matches is not None else []
        self.market_service = MarketService(self.market_store, clock=lambda: NOW)
        self.knowledge_store = InMemoryKnowledgeStore(chunks if chunks is not None else demo_chunks())
        self.knowledge_service = KnowledgeService(self.knowledge_store, embedder=None)
        self.app.dependency_overrides[get_works_service] = lambda: self.works_service
        self.app.dependency_overrides[get_market_service] = lambda: self.market_service
        self.app.dependency_overrides[get_knowledge_service] = lambda: self.knowledge_service

    @staticmethod
    def _extract(response) -> tuple[int, str]:
        assert response.status_code == 201, response.text
        data = response.json()["data"]
        return data["user"]["id"], data["access_token"]

    def register_inheritor(self, index: int = 1) -> tuple[int, str]:
        """经真实注册接口创建传承人账号，返回 ``(user_id, access_token)``。"""

        response = register_inheritor(
            self.client,
            username=f"artist_{index:02d}",
            phone=f"1380013{index:04d}",
            real_name=f"传承人{index}",
            studio_name=f"工作室{index}",
        )
        self.client.cookies.clear()
        return self._extract(response)

    def register_buyer(self, index: int = 1) -> tuple[int, str]:
        """经真实注册接口创建买家账号，返回 ``(user_id, access_token)``。"""

        response = register_buyer(
            self.client,
            username=f"buyer_{index:02d}",
            email=f"buyer{index:02d}@example.com",
        )
        self.client.cookies.clear()
        return self._extract(response)

    def close(self) -> None:
        self.auth.close()


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def response_error_text(response) -> str:
    """错误排查辅助：把响应状态与请求 ID 拼成断言信息。"""

    return f"status={response.status_code} body={response.text}"
