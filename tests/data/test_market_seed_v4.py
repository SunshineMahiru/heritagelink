"""市场种子 v4（batch4 孔网艺拍真实补采）一致性测试（2026-12-28 晚）。"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "data/seed"
DATE = "2026-12-28"


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_market_seed_v4_merges_batch4_and_states_gaps() -> None:
    rows = _jsonl(SEED / f"market_seed_data_v4_{DATE}.jsonl")
    manifest = json.loads((SEED / f"market_seed_v4_manifest_{DATE}.json").read_text(encoding="utf-8"))
    assert len(rows) == 316 == manifest["total"]
    assert manifest["added_batches"] == {
        "market_seed_data_batch3_2026-12-28.jsonl": 131,
        "market_seed_data_batch4_2026-12-28.jsonl": 55,
    }
    assert manifest["by_sub_type"] == {
        "blue_and_white": 82,
        "famille_rose": 91,
        "su_xiu": 125,
        "xiang_xiu": 18,
    }
    assert manifest["by_sub_type_transaction"] == {
        "blue_and_white": 45,
        "famille_rose": 44,
        "su_xiu": 23,
        "xiang_xiu": 8,
    }
    checks = manifest["checks"]
    assert checks["total_ge_240"] is True
    assert checks["blue_and_white_ge_50"] is True
    assert checks["famille_rose_ge_50"] is True
    assert checks["su_xiu_ge_50"] is True
    # 未达标项仍如实保留，禁止伪造
    assert checks["xiang_xiu_ge_50"] is False
    assert checks["all_transactions_ge_20"] is False
    assert checks["all_styles_ge_5"] is False
    assert manifest["gaps"]["xiang_xiu_total_missing"] == 32
    assert manifest["gaps"]["xiang_xiu_transaction_missing"] == 12
    assert manifest["gaps"]["styles_below_5"] == ["modern_minimalist"]
    assert manifest["style_matrix"]["ceramic"]["antique_replica"] == 42
    assert manifest["style_matrix"]["ceramic"]["modern_minimalist"] == 0


def test_batch4_scope_quality_filters() -> None:
    batch4 = _jsonl(SEED / f"market_seed_data_batch4_{DATE}.jsonl")
    assert len(batch4) == 55
    assert Counter(r["sub_type"] for r in batch4) == {
        "blue_and_white": 22,
        "famille_rose": 20,
        "xiang_xiu": 13,
    }
    for row in batch4:
        assert row["collected_at"] == DATE and row["info_date"] <= "2026-12-14"
        assert row["source_url"].startswith("https://www.kongpm.com/yplm/web/item/")
        # 线下拍结果未公开、画稿、织锦、宣纸类不收录
        assert "画稿" not in row["title"] and "织锦" not in row["title"]
        assert not any(bad in row["title"] for bad in ("泾县", "四尺", "宣纸", "一刀"))
        assert "已成交" in row["price_basis"] or row["price_basis"] == "起拍价=结拍价（流拍）"
        if "流拍" in row["price_basis"]:
            assert row["price_min"] == row["price_max"] > 0
        if row["sub_type"] in {"blue_and_white", "famille_rose"}:
            assert row["style_tag"] == "antique_replica"
            assert "仿" in row["title"] and ("青花" in row["title"] or "粉彩" in row["title"])
    xiang = [r for r in batch4 if r["sub_type"] == "xiang_xiu"]
    assert all("湘绣" in r["title"] for r in xiang)
    assert sum(1 for r in xiang if "已成交" in r["price_basis"]) == 7


def test_market_seed_v4_sources_and_coding() -> None:
    rows = _jsonl(SEED / f"market_seed_data_v4_{DATE}.jsonl")
    csv_rows = list(csv.DictReader((SEED / f"market_seed_data_v4_{DATE}_sources.csv").open(encoding="utf-8")))
    assert len(csv_rows) == len(rows) == 316
    assert len({(r["title"], r["price_max"], r["source_url"]) for r in rows}) == len(rows)
    for row in rows:
        assert row["price_basis"] in {"transaction", "unsold_starting_bid", "estimate"}
        assert row["price_max"] >= row["price_min"] >= 0
        assert row["data_deadline"] <= row["collected_at"]
    for name in (
        f"market_seed_data_v4_{DATE}.jsonl",
        f"market_seed_data_v4_{DATE}_sources.csv",
        f"market_seed_v4_manifest_{DATE}.json",
        f"market_seed_data_batch4_{DATE}.jsonl",
        f"market_seed_data_batch4_{DATE}_sources.csv",
        f"market_seed_batch4_manifest_{DATE}.json",
    ):
        raw = (SEED / name).read_bytes()
        assert b"\r\n" not in raw and raw.endswith(b"\n"), name
