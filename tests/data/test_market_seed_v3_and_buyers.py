"""市场种子 v3（batch3 真实补采）与买家档案扩充种子测试（90+ P0-5）。"""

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


def test_market_seed_v3_targets_and_honest_gaps() -> None:
    rows = _jsonl(SEED / f"market_seed_data_v3_{DATE}.jsonl")
    manifest = json.loads((SEED / f"market_seed_v3_manifest_{DATE}.json").read_text(encoding="utf-8"))
    assert len(rows) == 261 == manifest["total"]
    assert manifest["added_in_batch3"] == 131
    assert manifest["by_sub_type"] == {
        "blue_and_white": 60,
        "famille_rose": 71,
        "su_xiu": 125,
        "xiang_xiu": 5,
    }
    assert manifest["by_sub_type_transaction"] == {
        "blue_and_white": 25,
        "famille_rose": 28,
        "su_xiu": 23,
        "xiang_xiu": 1,
    }
    checks = manifest["checks"]
    assert checks["total_ge_240"] is True
    assert checks["blue_and_white_ge_50"] is True
    assert checks["famille_rose_ge_50"] is True
    assert checks["su_xiu_ge_50"] is True
    # 未达标项如实保留，禁止伪造
    assert checks["xiang_xiu_ge_50"] is False
    assert checks["all_transactions_ge_20"] is False
    assert checks["all_styles_ge_5"] is False
    assert manifest["gaps"]["xiang_xiu_total_missing"] == 45
    assert set(manifest["gaps"]["styles_below_5"]) == {"modern_minimalist", "antique_replica"}


def test_market_seed_v3_rows_semantics_and_scope() -> None:
    rows = _jsonl(SEED / f"market_seed_data_v3_{DATE}.jsonl")
    assert len({r["source_url"] for r in rows}) > 130  # 新增 batch3 单拍品详情页 URL
    for row in rows:
        assert row["price_basis"] in {"transaction", "unsold_starting_bid", "estimate"}
        assert row["data_deadline"] <= row["collected_at"]
        assert row["price_max"] >= row["price_min"] >= 0
        if row["price_basis"] == "unsold_starting_bid":
            assert row["price_min"] == row["price_max"]
    batch3 = _jsonl(SEED / f"market_seed_data_batch3_{DATE}.jsonl")
    assert len(batch3) == 131
    assert all(r["collected_at"] == DATE and r["info_date"] <= "2026-12-14" for r in batch3)
    assert all("specials/goods/goodsdetail/" in r["source_url"] for r in batch3)
    # 不改动 v2 冻结语义文件（仍 130 条）
    assert len(_jsonl(SEED / "market_seed_data_v2_2026-12-28.jsonl")) == 130


def test_sources_csv_consistent() -> None:
    rows = _jsonl(SEED / f"market_seed_data_v3_{DATE}.jsonl")
    csv_rows = list(csv.DictReader((SEED / f"market_seed_data_v3_{DATE}_sources.csv").open(encoding="utf-8")))
    assert len(csv_rows) == len(rows) == 261
    assert [r["source_url"] for r in csv_rows] == [r["source_url"] for r in rows]
    for name in (
        f"market_seed_data_v3_{DATE}.jsonl",
        f"market_seed_data_v3_{DATE}_sources.csv",
        f"market_seed_v3_manifest_{DATE}.json",
        f"market_seed_data_batch3_{DATE}.jsonl",
        f"market_seed_data_batch3_{DATE}_sources.csv",
    ):
        raw = (SEED / name).read_bytes()
        assert b"\r\n" not in raw and raw.endswith(b"\n"), name


def test_buyer_profiles_expansion_30() -> None:
    rows = _jsonl(SEED / "buyer_profiles_expansion_2026-12-28.jsonl")
    assert len(rows) == 30
    assert Counter(r["buyer_type"] for r in rows) == {
        "brand": 6,
        "platform": 6,
        "collector": 6,
        "designer": 6,
        "other": 6,
    }
    assert len({r["username"] for r in rows}) == 30
    for row in rows:
        assert row["interested_crafts"] and set(row["interested_crafts"]) <= {"ceramic", "embroidery"}
        assert row["budget_max"] >= row["budget_min"] >= 0
    crafts = Counter("+".join(sorted(r["interested_crafts"])) for r in rows)
    assert crafts["ceramic"] and crafts["embroidery"] and crafts["ceramic+embroidery"]
    script = (REPO / "data/scripts/seed_buyer_profiles_expansion.py").read_text(encoding="utf-8")
    assert "--dry-run" in script and "PasswordHasher" in script and "buyer_profiles" in script
