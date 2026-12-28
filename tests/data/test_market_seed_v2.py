"""市场种子 v2（语义补全版，2026-12-28）一致性测试（B-DT-08/09 数据侧）。"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "data/seed"
DATE = "2026-12-28"


def _rows() -> list[dict]:
    path = SEED / f"market_seed_data_v2_{DATE}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_price_basis_and_sale_status_consistent() -> None:
    rows = _rows()
    manifest = json.loads((SEED / f"market_seed_v2_manifest_{DATE}.json").read_text(encoding="utf-8"))
    assert len(rows) == 130 == manifest["total"]
    assert Counter(r["price_basis"] for r in rows) == {
        "transaction": 64,
        "unsold_starting_bid": 63,
        "estimate": 3,
    }
    assert Counter(r["sale_status"] for r in rows) == {"sold": 64, "unsold": 63, "unknown": 3}
    for r in rows:
        if r["price_basis"] == "transaction":
            assert r["sale_status"] == "sold"
        elif r["price_basis"] == "unsold_starting_bid":
            assert r["sale_status"] == "unsold"
            assert r["price_min"] == r["price_max"], "流拍样本只记录起拍价单点"
            assert "不是成交价" in r["price_note"]
        else:
            assert r["price_basis"] == "estimate" and r["sale_status"] == "unknown"
    # 刺绣子类真实成交仅 14 条（苏绣 13 + 湘绣 1），流拍 63 条必须被显式区分而不是混入成交价
    embroidery = [r for r in rows if r["craft_type"] == "embroidery"]
    assert Counter(r["price_basis"] for r in embroidery) == {
        "transaction": 14,
        "unsold_starting_bid": 63,
        "estimate": 3,
    }


def test_source_granularity_marks_list_pages_low_weight() -> None:
    rows = _rows()
    list_pages = [r for r in rows if r["source_granularity"] == "special_list_page"]
    assert len(list_pages) == 49
    assert all("/showspecial/" in r["source_url"] and r["source_quality_weight"] == 0.5 for r in list_pages)
    lot_pages = [r for r in rows if r["source_granularity"] == "lot_page"]
    assert len(lot_pages) == 81
    assert all(r["source_quality_weight"] == 1.0 for r in lot_pages)


def test_wide_interval_and_uniqueness() -> None:
    rows = _rows()
    wide = [r for r in rows if "wide_gt_10x" in r["price_interval_flag"]]
    assert len(wide) == 1
    assert wide[0]["price_max"] / wide[0]["price_min"] > 10
    assert ">10 倍" in wide[0]["price_note"]
    assert len({(r["title"], r["price_max"], r["source_url"]) for r in rows}) == 130
    # 不能把 130 条继续写成已满足 240 条扩充目标
    assert len(rows) < 240
    manifest = json.loads((SEED / f"market_seed_v2_manifest_{DATE}.json").read_text(encoding="utf-8"))
    assert any("240" in note for note in manifest["limitations"])


def test_sources_csv_matches_jsonl_and_lf() -> None:
    rows = _rows()
    csv_rows = list(csv.DictReader((SEED / f"market_seed_data_v2_{DATE}_sources.csv").open(encoding="utf-8")))
    assert len(csv_rows) == len(rows)
    assert [r["source_url"] for r in csv_rows] == [r["source_url"] for r in rows]
    for name in (f"market_seed_data_v2_{DATE}.jsonl", f"market_seed_data_v2_{DATE}_sources.csv", f"market_seed_v2_manifest_{DATE}.json"):
        raw = (SEED / name).read_bytes()
        assert b"\r\n" not in raw, name
        assert raw.endswith(b"\n"), name
