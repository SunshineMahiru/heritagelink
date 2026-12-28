"""市场与定价领域服务（P3-09，接口规范 6.1 / 6.2 / 6.10 / 6.11）。

- 一律基于 ``market_seed_data`` 静态样本与买家档案，不实时采集、不生成虚构增长率；
- 样本不足（<5 条）时趋势返回空中位数、需求等级 null，定价降级为成本锚点并写明限制；
- ``pricing-v1`` 公式见智能体方案设计 5.2：材料与人工成本为必填输入，平台默认小时费率与
  利润率假设由服务端配置，响应必须展示假设、限制与非实时声明。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol

from app.core.errors import ApiError
from app.core.permissions import require_inheritor, require_owner
from app.schemas.market import ConfirmPricingRequest, PricingRequest
from app.schemas.works import CRAFT_SUB_TYPES, STYLE_TAGS
from app.services.evidence import build_evidence
from app.services.works import WorkImageRecord, WorkRecord, format_time, serialize_work

TWO = Decimal("0.01")
DISCLAIMER = "基于人工整理样本，非实时行情"
INSUFFICIENT_LIMITATION = "市场样本不足，仅按成本锚点计算"
MIN_SAMPLES = 5
TIME_RANGE_MONTHS = {"1m": 1, "3m": 3, "6m": 6, "12m": 12}
DEFAULT_DATA_DEADLINE = date(2026, 12, 14)
DEFAULT_HOURLY_RATE = Decimal("50.00")
DEFAULT_MARGIN_RATE = Decimal("0.30")
FORMULA_VERSION = "pricing-v1"
MATCH_STATUSES = ("pending", "viewed", "interested", "negotiating", "deal", "rejected")
MATCH_ALGORITHM_VERSION = "match-v1"
# 买家类型与工艺大类的偏好亲和度（0~1）：用于匹配度中 0.1 权重的类型偏好分。
BUYER_TYPE_AFFINITY: dict[str, dict[str, float]] = {
    "ceramic": {"collector": 1.0, "brand": 0.8, "platform": 0.8, "designer": 0.6, "other": 0.4},
    "embroidery": {"designer": 1.0, "brand": 0.9, "platform": 0.8, "collector": 0.7, "other": 0.4},
}


def _q2(value: Decimal) -> Decimal:
    return value.quantize(TWO, rounding=ROUND_HALF_UP)


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(_q2(value), "f")


@dataclass(frozen=True)
class SeedRecord:
    craft_type: str
    sub_type: str
    style_tag: str | None
    price_min: Decimal
    price_max: Decimal
    channel: str
    source_url: str
    collected_at: date
    data_deadline: date
    price_basis: str = "transaction"


@dataclass
class MarketMatchRecord:
    match_id: int
    work_id: int
    buyer_id: int
    display_name: str
    buyer_type: str
    company_name: str | None
    interested_crafts: list[str]
    match_score: Decimal
    match_reason: str
    status: str
    created_at: datetime | None
    updated_at: datetime | None
    data_deadline: date


@dataclass
class BuyerProfileRecord:
    buyer_id: int
    buyer_type: str
    company_name: str | None
    interested_crafts: list[str]
    budget_min: Decimal | None
    budget_max: Decimal | None


@dataclass
class PricingSuggestionRecord:
    id: int
    work_id: int
    requested_by: int
    material_cost: Decimal
    hours_spent: Decimal
    hourly_rate: Decimal
    complexity_score: Decimal | None
    suggested_min: Decimal
    suggested_max: Decimal
    suggested_price: Decimal
    pricing_logic: str
    factors: list[dict[str, Any]]
    input_snapshot: dict[str, Any]
    formula_version: str
    data_deadline: date
    disclaimer: str
    created_at: datetime


@dataclass
class PricingConfirmationRecord:
    id: int
    pricing_id: int
    work_id: int
    price_min: Decimal
    price_max: Decimal
    currency: str
    note: str | None
    confirmed_by: int
    confirmed_at: datetime


@dataclass
class MarketStats:
    sample_count: int
    price_min: Decimal | None
    price_max: Decimal | None
    median: Decimal | None
    q1: Decimal | None
    q3: Decimal | None
    hot_styles: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    data_deadline: date = DEFAULT_DATA_DEADLINE
    n_sold: int = 0
    n_unsold: int = 0


def summarize_samples(samples: list[SeedRecord]) -> MarketStats:
    """仅用真实成交价（price_basis=transaction）样本统计价格分位数，流拍起拍价单列计数不计入。"""

    sold = [item for item in samples if item.price_basis == "transaction"]
    n_unsold = sum(1 for item in samples if item.price_basis == "unsold_starting_bid")
    if not sold:
        fallback_deadline = max((item.data_deadline for item in samples), default=DEFAULT_DATA_DEADLINE)
        return MarketStats(
            sample_count=0,
            price_min=None,
            price_max=None,
            median=None,
            q1=None,
            q3=None,
            data_deadline=fallback_deadline,
            n_sold=0,
            n_unsold=n_unsold,
        )

    def quantile(points: list[Decimal], ratio: Decimal) -> Decimal:
        ordered = sorted(points)
        if len(ordered) == 1:
            return ordered[0]
        position = ratio * Decimal(len(ordered) - 1)
        lower = int(position)
        upper = min(lower + 1, len(ordered) - 1)
        weight = position - Decimal(lower)
        return ordered[lower] + (ordered[upper] - ordered[lower]) * weight

    midpoints = [(item.price_min + item.price_max) / Decimal(2) for item in sold]
    style_counter = Counter(item.style_tag for item in sold if item.style_tag)
    hot_styles = [
        {"code": code, "sample_count": count}
        for code, count in sorted(style_counter.items(), key=lambda pair: (-pair[1], pair[0]))
    ][:5]
    sources_map: dict[str, date] = {}
    for item in sold:
        current = sources_map.get(item.source_url)
        if current is None or item.collected_at < current:
            sources_map[item.source_url] = item.collected_at
    sources = [
        {"source_url": url, "collected_at": collected.isoformat()} for url, collected in sorted(sources_map.items())
    ]
    deadline = max(item.data_deadline for item in sold)
    return MarketStats(
        sample_count=len(sold),
        price_min=min(midpoints),
        price_max=max(midpoints),
        median=quantile(midpoints, Decimal("0.5")),
        q1=quantile(midpoints, Decimal("0.25")),
        q3=quantile(midpoints, Decimal("0.75")),
        hot_styles=hot_styles,
        sources=sources,
        data_deadline=deadline,
        n_sold=len(sold),
        n_unsold=n_unsold,
    )


def demand_level_of(sample_count: int) -> str | None:
    if sample_count < MIN_SAMPLES:
        return None
    if sample_count >= 30:
        return "high"
    if sample_count >= 15:
        return "medium"
    return "low"


def compute_match_score(
    *,
    craft_type: str,
    interested_crafts: list[str],
    price_min: Decimal | None,
    price_max: Decimal | None,
    budget_min: Decimal | None,
    budget_max: Decimal | None,
    buyer_type: str | None = None,
) -> tuple[Decimal, str]:
    """确定性买家匹配度：工艺匹配 0.7、预算区间有交集 +0.2、买家类型偏好 +0.1。

    三项权重之和可达 1.0：类型偏好分 = 0.1 × 买家类型在该工艺大类下的亲和度
    （``BUYER_TYPE_AFFINITY``，未提供类型时按 0 计）。
    """

    score = Decimal("0.70") if craft_type in interested_crafts else Decimal("0.20")
    reasons: list[str] = []
    if craft_type in interested_crafts:
        reasons.append("买家关注该工艺")
    else:
        reasons.append("买家兴趣工艺未直接覆盖")
    has_work_price = price_min is not None or price_max is not None
    has_buyer_budget = budget_min is not None or budget_max is not None
    budget_overlap = True
    if price_min is not None and budget_max is not None and price_min > budget_max:
        budget_overlap = False
    if price_max is not None and budget_min is not None and price_max < budget_min:
        budget_overlap = False
    if has_work_price and has_buyer_budget and budget_overlap:
        score += Decimal("0.20")
        reasons.append("预算区间与作品价格区间有交集")
    elif has_work_price and has_buyer_budget:
        reasons.append("预算区间与作品价格区间未重叠")
    else:
        reasons.append("作品未定价或买家未设置预算，预算项不计分")
    affinity = BUYER_TYPE_AFFINITY.get(craft_type, {}).get(buyer_type or "", 0.0)
    if affinity > 0:
        score += Decimal("0.10") * Decimal(str(affinity))
        if affinity >= 0.8:
            reasons.append("买家类型与品类偏好高度匹配")
        else:
            reasons.append("买家类型与品类偏好一般")
    else:
        reasons.append("买家类型偏好未匹配")
    return min(score, Decimal("1")), "；".join(reasons)


class MarketStore(Protocol):
    async def seed_records(
        self, *, craft_type: str, sub_type: str | None, style_tag: str | None, since: date | None
    ) -> list[SeedRecord]: ...

    async def get_work(self, work_id: int) -> WorkRecord | None: ...

    async def images_for_work(self, work_id: int) -> list[WorkImageRecord]: ...

    async def analysis_complexity(self, work_id: int) -> tuple[bool, Decimal | None]: ...

    async def list_matches(
        self, *, work_id: int, status: str | None, min_score: Decimal | None, page: int, page_size: int
    ) -> tuple[list[MarketMatchRecord], int]: ...

    async def list_buyers(self) -> list[BuyerProfileRecord]: ...

    async def upsert_matches(
        self, *, work_id: int, entries: list[dict[str, Any]], algorithm_version: str, data_deadline: date
    ) -> list[int]: ...

    async def latest_pricing_confirmation(self, work_id: int) -> PricingConfirmationRecord | None: ...

    async def save_pricing(self, record: PricingSuggestionRecord) -> PricingSuggestionRecord: ...

    async def get_pricing(self, pricing_id: int) -> PricingSuggestionRecord | None: ...

    async def confirm_pricing(
        self,
        *,
        pricing: PricingSuggestionRecord,
        price_min: Decimal,
        price_max: Decimal,
        note: str | None,
        confirmed_by: int,
        expected_status: str,
        now: datetime,
    ) -> tuple[PricingConfirmationRecord, WorkRecord]: ...


class MarketService:
    def __init__(
        self,
        store: MarketStore,
        *,
        default_hourly_rate: Decimal = DEFAULT_HOURLY_RATE,
        margin_rate: Decimal = DEFAULT_MARGIN_RATE,
        clock: Callable[[], datetime] | None = None,
        url_signer: Callable[[str | None], str | None] | None = None,
    ) -> None:
        self._store = store
        self._default_hourly_rate = default_hourly_rate
        self._margin_rate = margin_rate
        self._clock = clock or (lambda: datetime.now(UTC))
        self._url_signer = url_signer

    # ------------------------------------------------------------------ 趋势
    async def get_trends(
        self,
        principal: Any,
        *,
        craft_type: str,
        sub_type: str | None = None,
        style: str | None = None,
        time_range: str = "6m",
    ) -> dict[str, Any]:
        if craft_type not in CRAFT_SUB_TYPES:
            raise ApiError(400, 40001, "工艺类型编码不合法")
        if sub_type is not None and sub_type not in CRAFT_SUB_TYPES[craft_type]:
            raise ApiError(400, 40001, "子类编码不属于当前工艺")
        if style is not None and style not in STYLE_TAGS[craft_type]:
            raise ApiError(400, 40001, "风格编码不属于当前工艺")
        if time_range not in TIME_RANGE_MONTHS:
            raise ApiError(400, 40001, "时间范围不合法")
        today = self._clock().astimezone(UTC).date()
        since = today - timedelta(days=30 * TIME_RANGE_MONTHS[time_range])
        samples = await self._store.seed_records(craft_type=craft_type, sub_type=sub_type, style_tag=style, since=since)
        stats = summarize_samples(samples)
        demand = demand_level_of(stats.sample_count)
        unsold_note = f"（另有 {stats.n_unsold} 条流拍起拍样本未计入成交价）" if stats.n_unsold else ""
        if stats.sample_count == 0:
            summary = f"当前筛选条件下暂无可用静态样本（真实成交样本 0 条）{unsold_note}，不生成市场结论。"
        elif stats.sample_count < MIN_SAMPLES:
            summary = (
                f"当前仅 {stats.sample_count} 条真实成交样本，低于最小样本量 {MIN_SAMPLES}{unsold_note}，"
                "仅展示样本价格区间，不判断需求热度。"
            )
        else:
            summary = (
                f"基于 {stats.sample_count} 条人工整理静态样本（数据截止 {stats.data_deadline.isoformat()}），"
                f"真实成交样本价格区间中点中位数为 {_money(stats.median)} 元，仅供参考{unsold_note}。"
            )
        return {
            "trend_summary": summary,
            "price_range": {
                "min": _money(stats.price_min),
                "max": _money(stats.price_max),
                "median": _money(stats.median),
                "q1": _money(stats.q1),
                "q3": _money(stats.q3),
            },
            "hot_styles": stats.hot_styles,
            "demand_level": demand,
            "sample_count": stats.sample_count,
            "n_sold": stats.n_sold,
            "n_unsold": stats.n_unsold,
            "price_basis": "transaction",
            "data_deadline": stats.data_deadline.isoformat(),
            "disclaimer": DISCLAIMER,
            "sources": stats.sources,
        }

    # ------------------------------------------------------------------ 匹配买家
    async def compute_and_save_matches(self, work_id: int) -> dict[str, Any]:
        """按全部启用买家档案计算匹配度并幂等 UPSERT 到 market_matches。

        返回批次标识 ``match_set_id``（本次写入/更新的最大 match_id）；无启用买家时返回 0。
        """

        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        buyers = await self._store.list_buyers()
        entries: list[dict[str, Any]] = []
        for buyer in buyers:
            score, reason = compute_match_score(
                craft_type=work.craft_type,
                interested_crafts=list(buyer.interested_crafts),
                price_min=work.price_min,
                price_max=work.price_max,
                budget_min=buyer.budget_min,
                budget_max=buyer.budget_max,
                buyer_type=buyer.buyer_type,
            )
            entries.append({"buyer_id": buyer.buyer_id, "match_score": score, "match_reason": reason})
        match_ids = await self._store.upsert_matches(
            work_id=work.id,
            entries=entries,
            algorithm_version=MATCH_ALGORITHM_VERSION,
            data_deadline=DEFAULT_DATA_DEADLINE,
        )
        return {
            "work_id": work.id,
            "match_set_id": max(match_ids) if match_ids else 0,
            "match_ids": match_ids,
            "generated": len(match_ids),
            "algorithm_version": MATCH_ALGORITHM_VERSION,
        }

    async def list_matches(
        self,
        principal: Any,
        *,
        work_id: int,
        status: str | None = None,
        min_score: Decimal | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        work = await self._store.get_work(work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        if status is not None and status not in MATCH_STATUSES:
            raise ApiError(400, 40001, "匹配状态不合法")
        if min_score is not None and not (Decimal("0") <= min_score <= Decimal("1")):
            raise ApiError(400, 40001, "最低匹配度须在 0~1 之间")
        records, total = await self._store.list_matches(
            work_id=work_id, status=status, min_score=min_score, page=page, page_size=page_size
        )
        if total == 0 and page == 1 and status is None and min_score is None:
            # 首次查询时按当前买家档案生成匹配记录，避免前端买家匹配面板长期为空。
            await self.compute_and_save_matches(work.id)
            records, total = await self._store.list_matches(
                work_id=work_id, status=status, min_score=min_score, page=page, page_size=page_size
            )
        items = [
            {
                "match_id": record.match_id,
                "work_id": record.work_id,
                "buyer": {
                    "buyer_id": record.buyer_id,
                    "display_name": record.display_name,
                    "buyer_type": record.buyer_type,
                    "company_name": record.company_name,
                    "interested_crafts": list(record.interested_crafts),
                },
                "match_score": float(record.match_score),
                "match_reason": record.match_reason,
                "status": record.status,
                "created_at": format_time(record.created_at),
                "updated_at": format_time(record.updated_at),
                "data_deadline": record.data_deadline.isoformat(),
                "evidence": build_evidence(
                    rule={
                        "match_score": float(record.match_score),
                        "match_reason": record.match_reason,
                        "algorithm_version": MATCH_ALGORITHM_VERSION,
                        "data_deadline": record.data_deadline.isoformat(),
                    }
                ),
            }
            for record in records
        ]
        total_pages = (total + page_size - 1) // page_size if total else 0
        return {"items": items, "total": total, "page": page, "page_size": page_size, "total_pages": total_pages}

    # ------------------------------------------------------------------ 定价
    async def _compute_pricing(
        self, principal: Any, payload: PricingRequest
    ) -> tuple[PricingSuggestionRecord, Decimal, list[str]]:
        """按 pricing-v1 公式计算定价建议草稿（不落库），供正式定价与情景模拟复用。"""

        require_inheritor(principal)
        work = await self._store.get_work(payload.work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        has_analysis, analysis_complexity = await self._store.analysis_complexity(payload.work_id)
        if not has_analysis:
            raise ApiError(409, 40903, "作品尚未完成分析，无法生成定价建议")
        now = self._clock()
        hourly_rate = payload.hourly_rate if payload.hourly_rate is not None else self._default_hourly_rate
        hourly_rate_source = "user" if payload.hourly_rate is not None else "platform_default"
        complexity = payload.complexity_score
        if complexity is None and analysis_complexity is not None:
            complexity = float(analysis_complexity)
        complexity_decimal = Decimal(str(complexity)) if complexity is not None else None

        samples = await self._store.seed_records(
            craft_type=work.craft_type, sub_type=work.sub_type, style_tag=None, since=None
        )
        stats = summarize_samples(samples)
        market_valid = stats.sample_count >= MIN_SAMPLES and stats.median is not None

        material_cost = _q2(payload.material_cost)
        hours_spent = _q2(payload.hours_spent)
        hourly_rate = _q2(hourly_rate)
        cost_floor = material_cost + hours_spent * hourly_rate
        limitations: list[str] = ["未包含税费、物流与平台佣金，请按实际经营情况调整。"]
        if hourly_rate_source == "platform_default":
            limitations.append(f"未提供小时费率，使用平台默认小时费率 ¥{_q2(hourly_rate)}/小时。")

        if complexity_decimal is not None:
            factor = Decimal("0.8") + Decimal("0.4") * complexity_decimal / Decimal("100")
            cost_target = cost_floor * factor * (Decimal("1") + self._margin_rate)
        else:
            factor = None
            cost_target = cost_floor * (Decimal("1") + self._margin_rate)

        if market_valid and complexity_decimal is not None:
            assert stats.median is not None
            suggested = max(cost_target, Decimal("0.4") * cost_target + Decimal("0.6") * stats.median)
            logic = (
                f"成本底线=材料成本 {_money(material_cost)} + 工时 {_q2(hours_spent)}×小时费率 {_money(hourly_rate)}"
                f"={_money(cost_floor)}；复杂度系数={factor:.4f}；成本目标={_money(cost_target)}；"
                f"市场有效（样本 {stats.sample_count} 条，中位数 {_money(stats.median)}），"
                f"建议价=max(成本目标, 0.4×成本目标+0.6×市场中位数)={_money(suggested)}。"
            )
        elif complexity_decimal is not None:
            suggested = cost_target
            limitations.insert(0, INSUFFICIENT_LIMITATION)
            logic = (
                f"成本底线={_money(cost_floor)}；复杂度系数={factor:.4f}；成本目标={_money(cost_target)}；"
                f"市场样本 {stats.sample_count} 条不足 {MIN_SAMPLES} 条，仅按成本锚点计算建议价。"
            )
        elif market_valid:
            assert stats.median is not None
            suggested = stats.median
            limitations.insert(0, "复杂度缺失，仅按市场样本中位数作为参考，不生成精确建议价。")
            logic = (
                f"复杂度缺失，市场有效（样本 {stats.sample_count} 条），"
                f"仅展示市场中位数 {_money(stats.median)} 作为参考。"
            )
        else:
            suggested = cost_target
            limitations.insert(0, "复杂度缺失，且" + INSUFFICIENT_LIMITATION + "。")
            logic = f"复杂度与市场数据均不足，仅按成本底线加利润率给出参考价 {_money(cost_target)}。"

        suggested_min = max(cost_floor, suggested * Decimal("0.9"))
        suggested_max = suggested * Decimal("1.1")
        if suggested_min > suggested:
            suggested_min = suggested
        if suggested_max < suggested:
            suggested_max = suggested

        factors = [
            {"factor": "材料与人工成本", "weight": 0.4, "impact": f"成本底线 {_money(cost_floor)} 元"},
            {
                "factor": "复杂度系数",
                "weight": 0.3,
                "impact": (
                    f"复杂度得分 {complexity if complexity is not None else '缺失'}，系数 {factor:.4f}"
                    if factor is not None
                    else "复杂度缺失，不参与计算"
                ),
            },
            {
                "factor": "市场样本中位数",
                "weight": 0.3,
                "impact": (
                    f"{_money(stats.median)} 元（样本 {stats.sample_count} 条）"
                    if market_valid
                    else "样本不足，未参与报价"
                ),
            },
        ]
        snapshot = {
            "work_id": work.id,
            "craft_type": work.craft_type,
            "sub_type": work.sub_type,
            "material_cost": _money(material_cost),
            "hours_spent": format(hours_spent, "f"),
            "hourly_rate": _money(hourly_rate),
            "hourly_rate_source": hourly_rate_source,
            "complexity_score": complexity,
            "margin_rate": str(self._margin_rate),
            "market_sample_count": stats.sample_count,
            "market_median": _money(stats.median) if market_valid else None,
            "formula_version": FORMULA_VERSION,
        }
        draft = PricingSuggestionRecord(
            id=0,
            work_id=work.id,
            requested_by=principal.user.id,
            material_cost=material_cost,
            hours_spent=hours_spent,
            hourly_rate=hourly_rate,
            complexity_score=complexity_decimal,
            suggested_min=_q2(suggested_min),
            suggested_max=_q2(suggested_max),
            suggested_price=_q2(suggested),
            pricing_logic=logic,
            factors=factors,
            input_snapshot=snapshot,
            formula_version=FORMULA_VERSION,
            data_deadline=stats.data_deadline,
            disclaimer=DISCLAIMER,
            created_at=now,
        )
        return draft, cost_target, limitations

    @staticmethod
    def _serialize_pricing(
        saved: PricingSuggestionRecord, cost_target: Decimal, limitations: list[str], *, pricing_id: int | None
    ) -> dict[str, Any]:
        return {
            "pricing_id": pricing_id,
            "work_id": saved.work_id,
            "currency": "CNY",
            "amount_unit": "yuan",
            "hours_unit": "hour",
            "material_cost": _money(saved.material_cost),
            "hours_spent": float(saved.hours_spent),
            "hourly_rate": _money(saved.hourly_rate),
            "suggested_min": _money(saved.suggested_min),
            "suggested_max": _money(saved.suggested_max),
            "suggested_price": _money(saved.suggested_price),
            "pricing_logic": saved.pricing_logic,
            "limitations": limitations,
            "factors": saved.factors,
            "input_snapshot": saved.input_snapshot,
            "cost_target": _money(cost_target),
            "formula_version": saved.formula_version,
            "pricing_version": saved.formula_version,
            "data_deadline": saved.data_deadline.isoformat(),
            "disclaimer": saved.disclaimer,
            "created_at": format_time(saved.created_at),
            "evidence": build_evidence(
                rule={
                    "pricing_logic": saved.pricing_logic,
                    "formula_version": saved.formula_version,
                    "cost_target": _money(cost_target),
                    "factors": saved.factors,
                    "input_snapshot": saved.input_snapshot,
                }
            ),
        }

    async def create_pricing(self, principal: Any, payload: PricingRequest) -> dict[str, Any]:
        draft, cost_target, limitations = await self._compute_pricing(principal, payload)
        saved = await self._store.save_pricing(draft)
        return self._serialize_pricing(saved, cost_target, limitations, pricing_id=saved.id)

    async def simulate_pricing(self, principal: Any, payload: PricingRequest) -> dict[str, Any]:
        """情景模拟：按相同公式实时重算，不写入 pricing_suggestions，不产生副作用。"""

        draft, cost_target, limitations = await self._compute_pricing(principal, payload)
        result = self._serialize_pricing(draft, cost_target, limitations, pricing_id=None)
        result.update({"simulated": True, "saved": False})
        return result

    async def confirm_pricing(self, principal: Any, pricing_id: int, payload: ConfirmPricingRequest) -> dict[str, Any]:
        require_inheritor(principal)
        pricing = await self._store.get_pricing(pricing_id)
        if pricing is None:
            raise ApiError(404, 40401, "资源不存在")
        work = await self._store.get_work(pricing.work_id)
        if work is None or work.deleted_at is not None:
            raise ApiError(404, 40401, "资源不存在")
        require_owner(principal, work.inheritor_user_id)
        if work.status != payload.expected_work_status:
            raise ApiError(409, 40903, "作品当前状态不允许确认定价")
        now = self._clock()
        confirmation, updated_work = await self._store.confirm_pricing(
            pricing=pricing,
            price_min=_q2(payload.price_min),
            price_max=_q2(payload.price_max),
            note=payload.note,
            confirmed_by=principal.user.id,
            expected_status=payload.expected_work_status,
            now=now,
        )
        images = await self._store.images_for_work(updated_work.id)
        return {
            "pricing_confirmation_id": confirmation.id,
            "pricing_id": pricing_id,
            "work_id": updated_work.id,
            "price_min": _money(confirmation.price_min),
            "price_max": _money(confirmation.price_max),
            "currency": confirmation.currency,
            "confirmed_by": confirmation.confirmed_by,
            "confirmed_at": format_time(confirmation.confirmed_at),
            "work": serialize_work(updated_work, images, detail=True, url_signer=self._url_signer),
        }
