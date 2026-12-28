#!/usr/bin/env python3
"""市场静态种子 v3（合并 v2 语义版 130 条 + batch3 真实补采 131 条，2026-12-28）。

输出：
- data/seed/market_seed_data_v3_2026-12-28.jsonl（261 条，含 v2 语义字段）
- data/seed/market_seed_data_v3_2026-12-28_sources.csv
- data/seed/market_seed_v3_manifest_2026-12-28.json（含子类/风格覆盖矩阵与如实缺口）

用法：
  python data/scripts/build_market_seed_v3.py --date 2026-12-28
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


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-28")
    args = ap.parse_args()
    v2_path = SEED / "market_seed_data_v2_2026-12-28.jsonl"
    b3_path = SEED / f"market_seed_data_batch3_{args.date}.jsonl"
    v2_rows = [json.loads(line) for line in v2_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    b3_raw = [json.loads(line) for line in b3_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    b3_rows = []
    for raw in b3_raw:
        basis = "transaction" if "已成交" in raw["price_basis"] else "unsold_starting_bid"
        note = (
            "已成交：price_min 为起拍价、price_max 为成交价"
            if basis == "transaction"
            else "流拍：记录的是起拍价，不是成交价；不得计入成交价中位数/分位数"
        )
        flags = []
        if float(raw["price_min"]) > 0 and float(raw["price_max"]) / float(raw["price_min"]) > 10:
            flags.append("wide_gt_10x")
        b3_rows.append(
            {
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
        )

    rows = v2_rows + b3_rows
    if len({(r["title"], r["price_max"], r["source_url"]) for r in rows}) != len(rows):
        raise SystemExit("v3 种子存在重复 (title, price_max, source_url)")
    out_jsonl = SEED / f"market_seed_data_v3_{args.date}.jsonl"
    out_jsonl.write_bytes("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8"))
    out_csv = SEED / f"market_seed_data_v3_{args.date}_sources.csv"
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    by_sub = Counter(r["sub_type"] for r in rows)
    tx_by_sub = Counter(r["sub_type"] for r in rows if r["price_basis"] == "transaction")
    by_style = Counter(r["style_tag"] for r in rows)
    style_matrix = {
        "ceramic": {
            style: by_style.get(style, 0) for style in STYLE_UNIVERSE["ceramic"]
        },
        "embroidery": {
            style: by_style.get(style, 0) for style in STYLE_UNIVERSE["embroidery"]
        },
    }
    gaps = {
        "subtype_ge_50": {sub: by_sub.get(sub, 0) < 50 for sub in ("blue_and_white", "famille_rose", "su_xiu", "xiang_xiu")},
        "transaction_ge_20": {sub: tx_by_sub.get(sub, 0) < 20 for sub in ("blue_and_white", "famille_rose", "su_xiu", "xiang_xiu")},
        "style_ge_5": {
            style: count < 5 for craft in style_matrix.values() for style, count in craft.items()
        },
    }
    manifest = {
        "version": f"market-seed-v3-{args.date}",
        "total": len(rows),
        "added_in_batch3": len(b3_rows),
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
            "note": "湘绣仅既有 5 条（含 1 条成交、3 条估价、1 条流拍）；雅昌 12 个可访问专场中无新增湘绣拍品；antique_replica / modern_minimalist 两类在真实拍品名称中无足够样本（0 条）——未伪造凑数，需后续真实补采。",
        },
        "files": {
            out_jsonl.name: _sha256(out_jsonl),
            out_csv.name: _sha256(out_csv),
        },
    }
    (SEED / f"market_seed_v3_manifest_{args.date}.json").write_bytes(
        (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps({k: manifest[k] for k in ("total", "added_in_batch3", "by_sub_type", "by_sub_type_transaction", "checks", "gaps")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
