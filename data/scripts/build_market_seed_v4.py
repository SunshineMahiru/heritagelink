#!/usr/bin/env python3
"""市场静态种子 v4（合并 v2 语义版 130 条 + batch3 131 条 + batch4 孔网艺拍 55 条，2026-12-28）。

batch4 来源：孔网艺拍（kongpm）公开拍品检索接口，见
`data/scripts/collect_market_seed_batch4_kongpm_2026-12-28.py`：
- 湘绣 +13（总 18，成交 8）；
- 青花 +22、粉彩 +20（均为真实「仿古」风格线索拍品，`antique_replica` 42）。

输出：
- data/seed/market_seed_data_v4_2026-12-28.jsonl
- data/seed/market_seed_data_v4_2026-12-28_sources.csv
- data/seed/market_seed_v4_manifest_2026-12-28.json（子类/风格覆盖矩阵与如实缺口）

用法：
  python data/scripts/build_market_seed_v4.py --date 2026-12-28
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "data/seed"
STYLE_UNIVERSE = {
    "ceramic": ["traditional_pattern", "modern_minimalist", "antique_replica", "artistic_innovation", "functional_ware"],
    "embroidery": ["traditional_theme", "realistic_delicate", "freehand_abstract", "double_sided", "modern_theme"],
}
BATCHES = ("market_seed_data_batch3_2026-12-28.jsonl", "market_seed_data_batch4_2026-12-28.jsonl")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize(raw: dict) -> dict:
    basis = "transaction" if "已成交" in raw["price_basis"] else "unsold_starting_bid"
    note = (
        "已成交：price_min 为起拍价、price_max 为成交价"
        if basis == "transaction"
        else "流拍：记录的是起拍价，不是成交价；不得计入成交价中位数/分位数"
    )
    flags = []
    if float(raw["price_min"]) > 0 and float(raw["price_max"]) / float(raw["price_min"]) > 10:
        flags.append("wide_gt_10x")
    return {
        "craft_type": raw["craft_type"],
        "sub_type": raw["sub_type"],
        "style_tag": raw["style_tag"],
        "price_basis": basis,
        "sale_status": "sold" if basis == "transaction" else "unsold",
        "price_min": raw["price_min"],
        "price_max": raw["price_max"],
        "price_note": note,
        "price_interval_flag": ",".join(flags),
        "channel": "auction",
        "source_url": raw["source_url"],
        "source_granularity": "lot_page",
        "source_quality_weight": 1.0,
        "collected_at": raw["collected_at"],
        "data_deadline": raw["data_deadline"],
        "title": raw["title"],
        "info_date": raw["info_date"],
        "raw_price_basis": raw["price_basis"],
        "verification": raw["verification"],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-28")
    args = ap.parse_args()
    v2_path = SEED / "market_seed_data_v2_2026-12-28.jsonl"
    v2_rows = [json.loads(line) for line in v2_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    extra_rows: list[dict] = []
    added: dict[str, int] = {}
    for name in BATCHES:
        path = SEED / name
        raw_rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        added[name] = len(raw_rows)
        extra_rows.extend(normalize(raw) for raw in raw_rows)

    rows = v2_rows + extra_rows
    if len({(r["title"], r["price_max"], r["source_url"]) for r in rows}) != len(rows):
        raise SystemExit("v4 种子存在重复 (title, price_max, source_url)")
    out_jsonl = SEED / f"market_seed_data_v4_{args.date}.jsonl"
    out_jsonl.write_bytes("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8"))
    out_csv = SEED / f"market_seed_data_v4_{args.date}_sources.csv"
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    by_sub = Counter(r["sub_type"] for r in rows)
    tx_by_sub = Counter(r["sub_type"] for r in rows if r["price_basis"] == "transaction")
    by_style = Counter(r["style_tag"] for r in rows)
    style_matrix = {
        "ceramic": {style: by_style.get(style, 0) for style in STYLE_UNIVERSE["ceramic"]},
        "embroidery": {style: by_style.get(style, 0) for style in STYLE_UNIVERSE["embroidery"]},
    }
    gaps = {
        "subtype_ge_50": {sub: by_sub.get(sub, 0) < 50 for sub in ("blue_and_white", "famille_rose", "su_xiu", "xiang_xiu")},
        "transaction_ge_20": {sub: tx_by_sub.get(sub, 0) < 20 for sub in ("blue_and_white", "famille_rose", "su_xiu", "xiang_xiu")},
        "style_ge_5": {
            style: count < 5 for craft in style_matrix.values() for style, count in craft.items()
        },
    }
    manifest = {
        "version": f"market-seed-v4-{args.date}",
        "total": len(rows),
        "added_batches": added,
        "by_sub_type": dict(sorted(by_sub.items())),
        "by_sub_type_transaction": dict(sorted(tx_by_sub.items())),
        "by_price_basis": dict(sorted(Counter(r["price_basis"] for r in rows).items())),
        "by_sale_status": dict(sorted(Counter(r["sale_status"] for r in rows).items())),
        "by_style_tag": dict(sorted(by_style.items())),
        "style_matrix": style_matrix,
        "by_source_granularity": dict(sorted(Counter(r["source_granularity"] for r in rows).items())),
        "checks": {
            "total_ge_240": len(rows) >= 240,
            "blue_and_white_ge_50": by_sub.get("blue_and_white", 0) >= 50,
            "famille_rose_ge_50": by_sub.get("famille_rose", 0) >= 50,
            "su_xiu_ge_50": by_sub.get("su_xiu", 0) >= 50,
            "xiang_xiu_ge_50": by_sub.get("xiang_xiu", 0) >= 50,
            "all_transactions_ge_20": all(tx_by_sub.get(sub, 0) >= 20 for sub in ("blue_and_white", "famille_rose", "su_xiu", "xiang_xiu")),
            "all_styles_ge_5": all(not v for v in gaps["style_ge_5"].values()),
        },
        "gaps": {
            "xiang_xiu_total_missing": max(0, 50 - by_sub.get("xiang_xiu", 0)),
            "xiang_xiu_transaction_missing": max(0, 20 - tx_by_sub.get("xiang_xiu", 0)),
            "styles_below_5": [style for style, missing in gaps["style_ge_5"].items() if missing],
            "note": (
                "batch4 从孔网艺拍公开检索接口真实补采：湘绣检索命中 31 条，仅收录可确定口径的 13 条"
                "（线下拍结果未公开、画稿、织锦不收录），湘绣合计 18 条（成交 8）仍不足 50/20；"
                "antique_replica 补齐至 42 条；modern_minimalist 在青花/粉彩真实拍品中仍无足够样本"
                "（0 条）——均未伪造凑数。"
            ),
        },
        "files": {
            out_jsonl.name: _sha256(out_jsonl),
            out_csv.name: _sha256(out_csv),
        },
    }
    (SEED / f"market_seed_v4_manifest_{args.date}.json").write_bytes(
        (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps({k: manifest[k] for k in ("total", "added_batches", "by_sub_type", "by_sub_type_transaction", "style_matrix", "checks", "gaps")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
