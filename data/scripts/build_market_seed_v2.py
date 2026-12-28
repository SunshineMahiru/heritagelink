#!/usr/bin/env python3
"""生成市场静态种子 v2（语义补全版，2026-12-28）。

审计 B-DT-08 / B-DT-09 的数据侧整改：
- 为 130 条既有种子显式补充 `price_basis`（transaction / unsold_starting_bid / estimate）、
  `sale_status`（sold / unsold / unknown）、`price_note`（价格口径说明，明确流拍起拍价不是成交价）、
  `source_granularity`（lot_page / special_list_page）与 `source_quality_weight`（1.0 / 0.5）；
- 对 `showspecial/<id>` 专场列表页来源（49 条）标记 `source_granularity=special_list_page` 与低权重，
  不伪造具体拍品详情页链接；
- 对 >10 倍超宽区间（1 条，200~5700）写入 `price_interval_flag=wide_gt_10x` 与原因说明；
- 输出 JSONL、逐条来源 CSV 与统计 manifest，供 A 侧市场统计按 `price_basis='transaction'` 过滤成交价口径，
  以及后续生产库迁移/导入使用。

用法（仓库根目录）：
  python data/scripts/build_market_seed_v2.py --date 2026-12-28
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
BATCHES = [
    ("market_seed_data_batch1.jsonl", "market_seed_data_batch1_sources.csv"),
    ("market_seed_data_batch2.jsonl", "market_seed_data_batch2_sources.csv"),
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def classify_price_basis(raw: str) -> tuple[str, str, str]:
    text = raw or ""
    if "已成交" in text or "落槌价" in text:
        return "transaction", "sold", "已成交：price_min 为起拍价、price_max 为落槌/成交价；若两者相等则为单点成交价"
    if "流拍" in text:
        return "unsold_starting_bid", "unsold", "流拍：记录的是起拍价，不是成交价；不得计入成交价中位数/分位数"
    if "估价" in text:
        return "estimate", "unknown", "拍卖估价区间：非成交价，单独列示、不计入成交价中位数"
    return "unknown", "unknown", f"原表价格依据未识别：{text[:60]}"


def classify_source(url: str) -> tuple[str, float]:
    if "/showspecial/" in url:
        return "special_list_page", 0.5
    return "lot_page", 1.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-28")
    args = ap.parse_args()

    jsonl_rows: list[dict] = []
    source_rows: list[dict] = []
    for jsonl_name, csv_name in BATCHES:
        file_rows = [
            json.loads(line)
            for line in (SEED / jsonl_name).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        csv_rows = list(csv.DictReader((SEED / csv_name).open(encoding="utf-8")))
        if len(file_rows) != len(csv_rows):
            raise SystemExit(f"{jsonl_name} 与 {csv_name} 条数不一致：{len(file_rows)} vs {len(csv_rows)}")
        for batch, src in zip(file_rows, csv_rows, strict=True):
            if batch["source_url"] != src["source_url"] or float(batch["price_min"]) != float(src["price_min"]):
                raise SystemExit(f"批次 {src['batch_no']} JSONL 与来源 CSV 不对齐")
            jsonl_rows.append(batch)
            source_rows.append(src)

    enriched: list[dict] = []
    # 同一 url 在列表页时补一个来源定位说明（第几条/专场），便于复核可追溯
    for batch, src in zip(jsonl_rows, source_rows, strict=True):
        price_basis, sale_status, price_note = classify_price_basis(src.get("price_basis", ""))
        granularity, weight = classify_source(batch["source_url"])
        price_min, price_max = float(batch["price_min"]), float(batch["price_max"])
        flags: list[str] = []
        if price_min > 0 and price_max / price_min > 10:
            flags.append("wide_gt_10x")
            price_note += "；价格区间跨度 >10 倍（起拍价与估价/成交价口径不同所致），仅作宽范围参考"
        if price_min == price_max and price_basis == "transaction":
            flags.append("single_point_transaction")
        if granularity == "special_list_page":
            price_note += "；来源为专场列表页（非单拍品详情页），来源粒度低、权重 0.5"
        item = {
            "craft_type": batch["craft_type"],
            "sub_type": batch["sub_type"],
            "style_tag": batch["style_tag"],
            "price_basis": price_basis,
            "sale_status": sale_status,
            "price_min": batch["price_min"],
            "price_max": batch["price_max"],
            "price_note": price_note,
            "price_interval_flag": ",".join(flags),
            "channel": batch["channel"],
            "source_url": batch["source_url"],
            "source_granularity": granularity,
            "source_quality_weight": weight,
            "collected_at": batch["collected_at"],
            "data_deadline": batch["data_deadline"],
            "title": src.get("title", ""),
            "info_date": src.get("info_date", ""),
            "raw_price_basis": src.get("price_basis", ""),
            "verification": src.get("verification", ""),
        }
        enriched.append(item)

    out_jsonl = SEED / f"market_seed_data_v2_{args.date}.jsonl"
    out_jsonl.write_bytes(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in enriched).encode("utf-8")
    )
    out_csv = SEED / f"market_seed_data_v2_{args.date}_sources.csv"
    fieldnames = list(enriched[0].keys())
    with out_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for item in enriched:
            writer.writerow(item)

    manifest = {
        "version": f"market-seed-v2-{args.date}",
        "source_files": [b[0] for b in BATCHES] + [b[1] for b in BATCHES],
        "total": len(enriched),
        "by_price_basis": dict(sorted(Counter(i["price_basis"] for i in enriched).items())),
        "by_sale_status": dict(sorted(Counter(i["sale_status"] for i in enriched).items())),
        "by_sub_type": dict(sorted(Counter(i["sub_type"] for i in enriched).items())),
        "by_sub_type_x_price_basis": {
            f"{sub}|{basis}": count
            for (sub, basis), count in sorted(Counter((i["sub_type"], i["price_basis"]) for i in enriched).items())
        },
        "by_style_tag": dict(sorted(Counter(i["style_tag"] for i in enriched).items())),
        "by_source_granularity": dict(sorted(Counter(i["source_granularity"] for i in enriched).items())),
        "flags": dict(sorted(Counter(flag for i in enriched for flag in i["price_interval_flag"].split(",") if flag).items())),
        "uniqueness": {
            "title_price_max_source_url_unique": len(
                {(i["title"], i["price_max"], i["source_url"]) for i in enriched}
            )
            == len(enriched),
            "source_url_unique": len({i["source_url"] for i in enriched}),
        },
        "files": {
            out_jsonl.name: _sha256(out_jsonl),
            out_csv.name: _sha256(out_csv),
        },
        "limitations": [
            "全国拍卖样本均来自公开页面人工摘录（雅昌得藏/雅昌拍卖结果/孔网艺拍），非实时行情",
            "49 条来源为专场列表页（showspecial/309、2718），未定位到单拍品详情页，已标记 special_list_page 与权重 0.5",
            "扩充至 ≥240 条、四子类各 ≥50 与真实成交各 ≥20、10 风格全覆盖尚未完成（需真实补采，禁止伪造凑数）",
        ],
    }
    manifest_path = SEED / f"market_seed_v2_manifest_{args.date}.json"
    manifest_path.write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
