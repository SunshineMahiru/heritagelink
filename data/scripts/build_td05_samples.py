#!/usr/bin/env python3
"""构建 TD-05 低置信度样本正式分档清单（P4-01 测试数据准备，成员B 主责）。

数据源：成员A 导出的 v4 逐样本预测 `docs/testing/evidence/v4-per-sample-predictions-2026-12-26/`
（test/validation 各 81 行，`confidence` 为主字段，口径 = API `sub_confidence`：
按工艺头预测大类路由到对应子类分类器后的条件 softmax 最大值）。

分档规则（严格按主字段 `confidence`）：
- `lt_0.6`：confidence < 0.6
- `0.6_to_0.8`：0.6 <= confidence < 0.8
- `ge_0.8`：confidence >= 0.8（仅统计，不进入低置信度清单）

输出到 `docs/testing/evidence/TD-05-2026-12-26/`：
- `td05_low_confidence_samples.csv`：两个低置信度分档的全部样本行（test + validation）
- `summary.json`：分档计数、错分数、sample_id 列表、源文件 SHA-256 与口径说明

用法（仓库根目录）：
  python data/scripts/build_td05_samples.py
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "docs/testing/evidence/v4-per-sample-predictions-2026-12-26"
OUT = REPO / "docs/testing/evidence/TD-05-2026-12-26"
SPLITS = ("test", "validation")
BINS = ("lt_0.6", "0.6_to_0.8")
OUT_FIELDS = [
    "split",
    "bin",
    "sample_id",
    "image",
    "true_craft",
    "craft_pred",
    "craft_confidence",
    "true_sub_type",
    "predicted",
    "confidence",
    "correct",
    "joint_predicted",
    "joint_confidence",
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _bin_of(confidence: float) -> str:
    if confidence < 0.6:
        return "lt_0.6"
    if confidence < 0.8:
        return "0.6_to_0.8"
    return "ge_0.8"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions-dir", default=str(SRC))
    ap.add_argument("--out-dir", default=str(OUT))
    args = ap.parse_args()
    src, out = Path(args.predictions_dir), Path(args.out_dir)
    src_summary = json.loads((src / "summary.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)

    rows_out: list[dict] = []
    splits_summary: dict = {}
    source_sha: dict[str, str] = {}
    for split in SPLITS:
        csv_path = src / f"{split}_predictions.csv"
        source_sha[csv_path.name] = _sha256(csv_path)
        rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
        bins: dict[str, list[dict]] = {"lt_0.6": [], "0.6_to_0.8": [], "ge_0.8": []}
        for row in rows:
            bins[_bin_of(float(row["confidence"]))].append(row)
        expected = src_summary["splits"][split]["api_conditional"]["confidence_bins"]
        for key in ("lt_0.6", "0.6_to_0.8", "ge_0.8"):
            got = [r["sample_id"] for r in bins[key]]
            if got != expected[key]["sample_ids"]:
                raise SystemExit(f"{split}/{key} 与源 summary 分档不一致")
            if len(got) != expected[key]["count"]:
                raise SystemExit(f"{split}/{key} 计数与源 summary 不一致")
        for key in BINS:
            for r in bins[key]:
                rows_out.append(
                    {
                        "split": split,
                        "bin": key,
                        "sample_id": r["sample_id"],
                        "image": r["image"],
                        "true_craft": r["true_craft"],
                        "craft_pred": r["craft_pred"],
                        "craft_confidence": r["craft_confidence"],
                        "true_sub_type": r["true_sub_type"],
                        "predicted": r["predicted"],
                        "confidence": r["confidence"],
                        "correct": r["correct"],
                        "joint_predicted": r["joint_predicted"],
                        "joint_confidence": r["joint_confidence"],
                    }
                )
        splits_summary[split] = {
            "total": len(rows),
            "bins": {
                key: {
                    "count": len(bins[key]),
                    "misclassified_count": sum(1 for r in bins[key] if r["correct"] != "True"),
                    "correct_count": sum(1 for r in bins[key] if r["correct"] == "True"),
                    "sample_ids": [r["sample_id"] for r in bins[key]],
                }
                for key in ("lt_0.6", "0.6_to_0.8", "ge_0.8")
            },
        }
        for key in ("lt_0.6", "0.6_to_0.8"):
            print(split, key, len(bins[key]), "rows")

    with (out / "td05_low_confidence_samples.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows_out)

    summary = {
        "task": "TD-05 低置信度样本（P4-01 测试数据准备）",
        "owner": "成员B（主责/成果）；数据源由成员A 导出（v4 权重与 data/releases/2026-12-26）",
        "date": "2026-12-26",
        "model_version": src_summary.get("model_version"),
        "dataset_manifest": "data/releases/2026-12-26",
        "confidence_field": "confidence（主字段，API sub_confidence 口径：按工艺头预测大类路由到对应子类分类器后的条件 softmax 最大值；与 /infer 返回一致）",
        "thresholds": {
            "lt_0.6": "confidence < 0.6",
            "0.6_to_0.8": "0.6 <= confidence < 0.8",
            "ge_0.8": "confidence >= 0.8",
        },
        "selection_rule": "仅将 confidence < 0.6 与 0.6 <= confidence < 0.8 的样本写入 td05_low_confidence_samples.csv；confidence >= 0.8 仅在 summary 计数，不入低置信度清单",
        "source": {
            "dir": "docs/testing/evidence/v4-per-sample-predictions-2026-12-26",
            "summary_sha256": _sha256(src / "summary.json"),
            "csv_sha256": source_sha,
        },
        "total_low_confidence": len(rows_out),
        "splits": splits_summary,
        "notes": [
            "162 行 predicted 与 joint_predicted 一致；置信度分档使用主字段 confidence，不混用 joint_confidence（评估口径）",
            "低置信度样本用于 UI 置信度兜底 / 人工确认分支与异常场景测试；高置信度不等于正确（test >=0.8 中仍有 8 张错分）",
            "validation 12 张错分含 3 张工艺大类误判（均把陶瓷误判为刺绣），低置信度样本以真实标签 true_sub_type 与预测 predicted 字段如实记录",
            "未修改任何图片、标签、权重或评估口径",
        ],
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("total low confidence", len(rows_out), "->", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
