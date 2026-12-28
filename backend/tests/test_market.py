"""市场趋势、匹配查询与 pricing-v1 定价测试（P3-09）。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.errors import ApiError
from app.schemas.market import ConfirmPricingRequest, PricingRequest
from app.services.market import (
    INSUFFICIENT_LIMITATION,
    BuyerProfileRecord,
    MarketMatchRecord,
    MarketService,
    PricingConfirmationRecord,
    PricingSuggestionRecord,
    SeedRecord,
    compute_match_score,
    summarize_samples,
)
from app.services.works import WorkRecord

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


def _principal(role: str = "inheritor", user_id: int = 1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id, role=role))


def _seed(
    index: int,
    min_price: int,
    max_price: int,
    *,
    style: str = "traditional_pattern",
    sub_type: str = "blue_and_white",
    days_ago: int = 0,
) -> SeedRecord:
    return SeedRecord(
        craft_type="ceramic",
        sub_type=sub_type,
        style_tag=style,
        price_min=Decimal(min_price),
        price_max=Decimal(max_price),
        channel="auction",
        source_url=f"https://example.com/{index}",
        collected_at=date(2026, 12, 10 - days_ago),
        data_deadline=date(2026, 12, 14),
    )


class InMemoryMarketStore:
    def __init__(
        self,
        seeds=None,
        *,
        work: WorkRecord | None = None,
        has_analysis: bool = True,
        complexity: Decimal | None = Decimal("50"),
    ):
        self.seeds = seeds or []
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
        self.matches: list[MarketMatchRecord] = []
        self.buyers: list[BuyerProfileRecord] = []
        self.pricings: dict[int, PricingSuggestionRecord] = {}
        self.confirmations: dict[int, PricingConfirmationRecord] = {}
        self._next_pricing = 1
        self._next_confirmation = 1
        self._next_match = 1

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

    async def list_buyers(self):
        return list(self.buyers)

    async def upsert_matches(self, *, work_id, entries, algorithm_version, data_deadline):
        ids: list[int] = []
        for entry in entries:
            existing = next((m for m in self.matches if m.work_id == work_id and m.buyer_id == entry["buyer_id"]), None)
            buyer = next(b for b in self.buyers if b.buyer_id == entry["buyer_id"])
            if existing is None:
                record = MarketMatchRecord(
                    match_id=self._next_match,
                    work_id=work_id,
                    buyer_id=buyer.buyer_id,
                    display_name=buyer.company_name or f"买家{buyer.buyer_id}",
                    buyer_type=buyer.buyer_type,
                    company_name=buyer.company_name,
                    interested_crafts=list(buyer.interested_crafts),
                    match_score=Decimal(str(entry["match_score"])),
                    match_reason=entry["match_reason"],
                    status="pending",
                    created_at=NOW,
                    updated_at=NOW,
                    data_deadline=data_deadline,
                )
                self._next_match += 1
                self.matches.append(record)
            else:
                record = replace(
                    existing,
                    match_score=Decimal(str(entry["match_score"])),
                    match_reason=entry["match_reason"],
                    updated_at=NOW,
                    data_deadline=data_deadline,
                )
                self.matches[self.matches.index(existing)] = record
            ids.append(record.match_id)
        return ids

    async def latest_pricing_confirmation(self, work_id):
        rows = [c for c in self.confirmations.values() if c.work_id == work_id]
        return max(rows, key=lambda c: (c.confirmed_at, c.id)) if rows else None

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


def _six_seeds() -> list[SeedRecord]:
    return [
        _seed(1, 100, 100),
        _seed(2, 200, 200),
        _seed(3, 300, 300, style="modern_minimalist"),
        _seed(4, 400, 400),
        _seed(5, 500, 500, style="modern_minimalist"),
        _seed(6, 600, 600),
    ]


def test_summarize_samples_quantiles_styles_and_sources() -> None:
    stats = summarize_samples(_six_seeds())
    assert stats.sample_count == 6
    assert stats.price_min == Decimal("100")
    assert stats.price_max == Decimal("600")
    assert stats.median == Decimal("350")
    assert stats.q1 == Decimal("225")
    assert stats.q3 == Decimal("475")
    assert stats.hot_styles == [
        {"code": "traditional_pattern", "sample_count": 4},
        {"code": "modern_minimalist", "sample_count": 2},
    ]
    assert [item["source_url"] for item in stats.sources] == sorted(item["source_url"] for item in stats.sources)
    empty = summarize_samples([])
    assert empty.sample_count == 0 and empty.median is None and empty.data_deadline == date(2026, 12, 14)


def test_trends_insufficient_and_sufficient_samples() -> None:
    service = MarketService(InMemoryMarketStore(seeds=[_seed(1, 100, 200), _seed(2, 300, 400)]), clock=lambda: NOW)

    async def scenario() -> None:
        insufficient = await service.get_trends(_principal(), craft_type="ceramic", time_range="12m")
        assert insufficient["sample_count"] == 2
        assert insufficient["demand_level"] is None
        assert insufficient["disclaimer"] == "基于人工整理样本，非实时行情"
        assert "低于最小样本量" in insufficient["trend_summary"]

        service._store.seeds = _six_seeds()
        suff = await service.get_trends(
            _principal("buyer"), craft_type="ceramic", sub_type="blue_and_white", time_range="12m"
        )
        assert suff["sample_count"] == 6
        assert suff["demand_level"] == "low"
        assert suff["price_range"]["median"] == "350.00"
        assert suff["hot_styles"][0]["code"] == "traditional_pattern"
        assert suff["data_deadline"] == "2026-12-14"

        # 时间窗口过滤：today=12-22，1m=30 天，2026-12-10 的样本仍在窗口内，构造更早样本被过滤
        service._store.seeds = [replace(item, collected_at=date(2026, 10, 1)) for item in _six_seeds()]
        filtered = await service.get_trends(_principal(), craft_type="ceramic", time_range="1m")
        assert filtered["sample_count"] == 0

    asyncio.run(scenario())


def test_trends_validation() -> None:
    service = MarketService(InMemoryMarketStore(seeds=_six_seeds()), clock=lambda: NOW)
    for kwargs in (
        {"craft_type": "jade"},
        {"craft_type": "ceramic", "sub_type": "su_xiu"},
        {"craft_type": "ceramic", "style": "modern_theme"},
        {"craft_type": "ceramic", "time_range": "24m"},
    ):
        with pytest.raises(ApiError) as exc_info:
            asyncio.run(service.get_trends(_principal(), **kwargs))
        assert exc_info.value.code == 40001


def test_pricing_v1_sufficient_market_and_cost_floor() -> None:
    service = MarketService(InMemoryMarketStore(seeds=_six_seeds()), clock=lambda: NOW)

    async def scenario() -> None:
        result = await service.create_pricing(
            _principal(),
            PricingRequest(work_id=1, material_cost="100", hours_spent=10, hourly_rate="20", complexity_score=50),
        )
        # cost_floor=100+10*20=300; factor=1.0; cost_target=300*1.3=390
        # market median=350 → max(390, 0.4*390+0.6*350=366)=390; min=max(300,351)=351; max=429
        assert result["suggested_price"] == "390.00"
        assert result["suggested_min"] == "351.00"
        assert result["suggested_max"] == "429.00"
        assert result["hourly_rate"] == "20.00"
        assert result["material_cost"] == "100.00"
        assert result["currency"] == "CNY"
        assert result["disclaimer"] == "基于人工整理样本，非实时行情"
        assert result["limitations"] == ["未包含税费、物流与平台佣金，请按实际经营情况调整。"]
        assert "市场有效" in result["pricing_logic"]
        assert result["data_deadline"] == "2026-12-14"

    asyncio.run(scenario())


def test_pricing_insufficient_market_uses_cost_anchor_and_default_rate() -> None:
    service = MarketService(InMemoryMarketStore(seeds=_six_seeds()[:2]), clock=lambda: NOW)

    async def scenario() -> None:
        result = await service.create_pricing(
            _principal(),
            PricingRequest(work_id=1, material_cost="100", hours_spent=10, complexity_score=50),
        )
        # default hourly 50 → cost_floor=600; factor=1.0; cost_target=780
        assert result["hourly_rate"] == "50.00"
        assert result["suggested_price"] == "780.00"
        assert result["suggested_min"] == "702.00"
        assert result["suggested_max"] == "858.00"
        assert INSUFFICIENT_LIMITATION in result["limitations"]
        assert any("平台默认小时费率" in item for item in result["limitations"])

    asyncio.run(scenario())


def test_pricing_requires_analysis_and_ownership() -> None:
    store = InMemoryMarketStore(seeds=_six_seeds(), has_analysis=False)
    service = MarketService(store, clock=lambda: NOW)
    payload = PricingRequest(work_id=1, material_cost="100", hours_spent=10, complexity_score=50)
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_pricing(_principal(), payload))
    assert exc_info.value.code == 40903

    store.has_analysis = True
    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_pricing(_principal("buyer", 3), payload))
    assert exc_info.value.code == 40301

    with pytest.raises(ApiError) as exc_info:
        asyncio.run(service.create_pricing(_principal(user_id=2), payload))
    assert exc_info.value.code == 40303

    with pytest.raises(ValueError):
        PricingRequest(work_id=1, material_cost="-1", hours_spent=1)
    with pytest.raises(ValueError):
        PricingRequest(work_id=1, material_cost="1.001", hours_spent=1)


def test_confirm_pricing_updates_work_and_rejects_wrong_status() -> None:
    store = InMemoryMarketStore(seeds=_six_seeds())
    service = MarketService(store, clock=lambda: NOW)

    async def scenario() -> None:
        created = await service.create_pricing(
            _principal(),
            PricingRequest(work_id=1, material_cost="100", hours_spent=10, hourly_rate="20", complexity_score=50),
        )
        with pytest.raises(ApiError) as exc_info:
            await service.confirm_pricing(
                _principal(user_id=2),
                created["pricing_id"],
                ConfirmPricingRequest(price_min="380", price_max="420", expected_work_status="analyzed"),
            )
        assert exc_info.value.code == 40303

        confirmed = await service.confirm_pricing(
            _principal(),
            created["pricing_id"],
            ConfirmPricingRequest(price_min="380", price_max="420", note="与买家协商", expected_work_status="analyzed"),
        )
        assert confirmed["currency"] == "CNY"
        assert confirmed["price_min"] == "380.00"
        assert confirmed["price_max"] == "420.00"
        assert confirmed["confirmed_by"] == 1
        assert confirmed["work"]["status"] == "matched"
        assert confirmed["work"]["price_min"] == "380.00"
        assert confirmed["work"]["price_max"] == "420.00"

        # 再次确认：工作状态已是 matched，不再允许 expected_status=analyzed
        with pytest.raises(ApiError) as exc_info:
            await service.confirm_pricing(
                _principal(),
                created["pricing_id"],
                ConfirmPricingRequest(price_min="380", price_max="420", expected_work_status="analyzed"),
            )
        assert exc_info.value.code == 40903

        with pytest.raises(ApiError) as exc_info:
            await service.confirm_pricing(
                _principal(), 999, ConfirmPricingRequest(price_min="1", price_max="2", expected_work_status="analyzed")
            )
        assert exc_info.value.code == 40401

    asyncio.run(scenario())


def test_matches_generated_without_preinserted_rows() -> None:
    store = InMemoryMarketStore(seeds=_six_seeds())
    store.buyers = [
        BuyerProfileRecord(
            buyer_id=10,
            buyer_type="collector",
            company_name="收藏家甲",
            interested_crafts=["ceramic"],
            budget_min=Decimal("100"),
            budget_max=Decimal("1000"),
        ),
        BuyerProfileRecord(
            buyer_id=11,
            buyer_type="brand",
            company_name="品牌乙",
            interested_crafts=["ceramic"],
            budget_min=Decimal("100"),
            budget_max=Decimal("1000"),
        ),
    ]
    assert store.matches == []
    service = MarketService(store, clock=lambda: NOW)

    async def scenario() -> None:
        page = await service.list_matches(_principal(), work_id=1)
        assert page["total"] == 2
        assert all(item["match_id"] > 0 for item in page["items"])
        assert all(0 < item["match_score"] <= 1 for item in page["items"])
        assert len(store.matches) == 2
        assert page["items"][0]["match_score"] >= page["items"][1]["match_score"]
        # 重复调用幂等：不新增行数
        again = await service.list_matches(_principal(), work_id=1)
        assert again["total"] == 2 and len(store.matches) == 2

        filtered = await service.list_matches(_principal(), work_id=1, status="pending", min_score=Decimal("0.78"))
        assert filtered["total"] == 2
        high_only = await service.list_matches(_principal(), work_id=1, status="pending", min_score=Decimal("0.8"))
        assert high_only["total"] == 1

        with pytest.raises(ApiError) as exc_info:
            await service.list_matches(_principal(user_id=9), work_id=1)
        assert exc_info.value.code == 40303

    asyncio.run(scenario())


def test_compute_match_score_real_type_preference_and_budget() -> None:
    score, reason = compute_match_score(
        craft_type="ceramic",
        interested_crafts=["ceramic"],
        price_min=Decimal("300"),
        price_max=Decimal("500"),
        budget_min=Decimal("400"),
        budget_max=Decimal("800"),
        buyer_type="collector",
    )
    assert score == Decimal("1.00")
    assert "买家类型" in reason
    no_budget, reason2 = compute_match_score(
        craft_type="ceramic",
        interested_crafts=["ceramic"],
        price_min=None,
        price_max=None,
        budget_min=Decimal("100"),
        budget_max=Decimal("200"),
        buyer_type="other",
    )
    assert no_budget == Decimal("0.74")
    assert "预算项不计分" in reason2
