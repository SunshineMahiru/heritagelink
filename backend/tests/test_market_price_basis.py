"""市场种子 price_basis 过滤统计与导入脚本校验测试（B-DT-08 / 跨域断链修复）。"""

from __future__ import annotations

import asyncio
import importlib.util
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.services.market import MarketService, SeedRecord, summarize_samples


def _seed(
    sub: str,
    pmin: str,
    pmax: str | None = None,
    basis: str = "transaction",
    tag: str = "traditional_theme",
) -> SeedRecord:
    return SeedRecord(
        craft_type="embroidery",
        sub_type=sub,
        style_tag=tag,
        price_min=Decimal(pmin),
        price_max=Decimal(pmax if pmax is not None else pmin),
        channel="auction",
        source_url=f"https://example.test/{basis}/{pmin}",
        collected_at=date(2026, 12, 20),
        data_deadline=date(2026, 12, 14),
        price_basis=basis,
    )


class _FakeStore:
    def __init__(self, rows: list[SeedRecord]) -> None:
        self._rows = rows

    async def seed_records(self, **kwargs: object) -> list[SeedRecord]:
        return list(self._rows)


def test_summarize_samples_excludes_unsold_starting_bids_from_price_stats() -> None:
    rows = [
        _seed("xiang_xiu", "1000"),
        _seed("xiang_xiu", "3000"),
        _seed("xiang_xiu", "50", basis="unsold_starting_bid"),
        _seed("xiang_xiu", "60", basis="unsold_starting_bid"),
        _seed("xiang_xiu", "70", basis="unsold_starting_bid"),
    ]
    stats = summarize_samples(rows)
    assert stats.sample_count == 2
    assert stats.n_sold == 2
    assert stats.n_unsold == 3
    assert stats.median == Decimal("2000.0")
    assert stats.price_min == Decimal("1000")


def test_get_trends_demand_level_and_counts_follow_sold_samples_only() -> None:
    # 总样本 11 条但成交仅 2 条：demand_level 不能因 9 条流拍样本被误判为 low/medium/high。
    rows = [_seed("xiang_xiu", str(2000 + i * 100)) for i in range(2)] + [
        _seed("xiang_xiu", "100", basis="unsold_starting_bid") for _ in range(9)
    ]
    service = MarketService(_FakeStore(rows), clock=lambda: datetime(2026, 12, 28, tzinfo=UTC))
    data = asyncio.run(service.get_trends(None, craft_type="embroidery", sub_type="xiang_xiu"))
    assert data["sample_count"] == 2
    assert data["n_sold"] == 2
    assert data["n_unsold"] == 9
    assert data["price_basis"] == "transaction"
    assert data["demand_level"] is None
    assert "2 条真实成交样本" in data["trend_summary"]
    assert "9 条流拍起拍样本未计入成交价" in data["trend_summary"]


def test_get_trends_only_unsold_returns_null_median() -> None:
    rows = [_seed("blue_and_white", "800", basis="unsold_starting_bid") for _ in range(6)]
    service = MarketService(_FakeStore(rows), clock=lambda: datetime(2026, 12, 28, tzinfo=UTC))
    data = asyncio.run(service.get_trends(None, craft_type="ceramic", sub_type="blue_and_white"))
    assert data["n_sold"] == 0 and data["n_unsold"] == 6 and data["sample_count"] == 0
    assert data["price_range"]["median"] is None
    assert data["demand_level"] is None


def _load_importer():
    script = Path(__file__).resolve().parents[2] / "data" / "scripts" / "import_market_seed.py"
    spec = importlib.util.spec_from_file_location("import_market_seed", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_importer_load_rows_validates_and_dry_run_summarizes(tmp_path: Path) -> None:
    importer = _load_importer()
    good = {
        "craft_type": "embroidery",
        "sub_type": "xiang_xiu",
        "style_tag": "traditional_theme",
        "price_min": 1200,
        "price_max": 1800,
        "channel": "auction",
        "source_url": "https://example.test/lot/1",
        "collected_at": "2026-12-20",
        "data_deadline": "2026-12-14",
        "price_basis": "transaction",
    }
    p = tmp_path / "seed.jsonl"
    p.write_text(__import__("json").dumps(good, ensure_ascii=False) + "\n", encoding="utf-8")
    rows = importer.load_rows(p)
    s = importer.summarize(rows)
    assert s["total"] == 1 and s["by_sub_type"]["xiang_xiu"]["n_sold"] == 1

    bad = dict(good, price_basis="fake_basis")
    p.write_text(__import__("json").dumps(bad, ensure_ascii=False) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="price_basis"):
        importer.load_rows(p)
