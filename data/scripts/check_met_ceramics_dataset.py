#!/usr/bin/env python3
"""Met CC0 陶瓷候选的 P2-06 去重与 P2-07 质量过滤检查（数据阶段）。

读取 ``data/met_open_access/met_ceramic_candidates_*.jsonl`` 中已下载的图片，
复用 ``model.data.pipeline.filter_and_dedupe`` 执行解码/尺寸/清晰度过滤与 dHash 近重复检测，
输出检查报告；并生成待人工核验（``needs_manual_review``）的队列 CSV。

说明：子类标签来自元数据匹配，未完成 P2-08 人工标注/交叉校验前均为候选标签；
本脚本不修改原始图片，仅输出元数据报告。
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from model.data.pipeline import filter_and_dedupe

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = REPO_ROOT / "data/met_open_access/met_ceramic_candidates_2026-12-24.jsonl"
DEFAULT_OUT_DIR = REPO_ROOT / "data/met_open_access"


def _load_manifest(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            items.append(json.loads(line))
    return items


def _downloaded_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in items:
        download = item.get("download") or {}
        local_path = str(download.get("local_path") or "")
        if local_path and (REPO_ROOT / local_path).is_file():
            result.append(item)
    return result


def _to_samples(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for item in items:
        local_path = str(item["download"]["local_path"])
        samples.append(
            {
                "sample_id": f"ceramic-{item['subclass']}-{item['object_id']}",
                "image": local_path,
                "craft_type": "ceramic",
                "sub_type": str(item["subclass"]),
                "style_tags": [],
            }
        )
    return samples


def _write_review_queue(items: list[dict[str, Any]], target: Path) -> int:
    pending = [item for item in items if item.get("match_status") == "needs_manual_review"]
    fields = [
        "object_id",
        "subclass_candidate",
        "local_path",
        "source_url",
        "title",
        "object_date",
        "period",
        "medium",
        "dimensions",
        "match_evidence",
        "review_result",
        "reviewer",
        "reviewed_at",
        "notes",
    ]
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in pending:
            local_path = str((item.get("download") or {}).get("local_path") or "")
            writer.writerow(
                {
                    "object_id": item["object_id"],
                    "subclass_candidate": item["subclass"],
                    "local_path": local_path,
                    "source_url": item["object_url"],
                    "title": item.get("title") or "",
                    "object_date": item.get("object_date") or "",
                    "period": item.get("period") or "",
                    "medium": item.get("medium") or "",
                    "dimensions": item.get("dimensions") or "",
                    "match_evidence": item.get("match_evidence") or "",
                    "review_result": "",
                    "reviewer": "",
                    "reviewed_at": "",
                    "notes": "",
                }
            )
    return len(pending)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--duplicate-threshold", type=int, default=5)
    parser.add_argument("--min-width", type=int, default=256)
    parser.add_argument("--min-height", type=int, default=256)
    parser.add_argument("--min-blur-score", type=float, default=1.0)
    args = parser.parse_args(argv)

    manifest_path = Path(args.manifest)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    items = _load_manifest(manifest_path)
    downloaded = _downloaded_items(items)
    samples = _to_samples(downloaded)
    kept, quality_report, dedupe_report = filter_and_dedupe(
        samples,
        REPO_ROOT,
        min_width=args.min_width,
        min_height=args.min_height,
        min_blur_score=args.min_blur_score,
        duplicate_threshold=args.duplicate_threshold,
    )
    summary = {
        "generated_at": datetime.now(UTC).isoformat(),
        "manifest": str(manifest_path.relative_to(REPO_ROOT)).replace("\\", "/"),
        "scope": "Met Open Access 陶瓷候选（P2-06 去重 / P2-07 质量过滤；P2-08 人工标注未完成）",
        "manifest_candidates": len(items),
        "downloaded_images": len(downloaded),
        "passed_quality": len(kept) + quality_report["duplicate_dropped_count"],
        "kept_after_dedupe": len(kept),
        "quality_report": quality_report,
        "dedupe_report": dedupe_report,
        "notes": [
            "子类标签来自元数据匹配，未完成 P2-08 人工标注/双人交叉校验前为候选标签；",
            "needs_manual_review 候选已写入人工核验队列 CSV，review_result 等字段留空由人工填写；",
            "近重复样本仅生成报告，不自动删除原始图片。",
        ],
    }
    report_path = out_dir / "met_ceramic_quality_dedupe_report_2026-12-24.json"
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    queue_path = out_dir / "manual_review_queue_2026-12-24.csv"
    queue_count = _write_review_queue(items, queue_path)
    print(
        json.dumps(
            {
                "report": str(report_path),
                "queue": str(queue_path),
                "manifest_candidates": len(items),
                "downloaded_images": len(downloaded),
                "passed_quality": len(kept) + quality_report["duplicate_dropped_count"],
                "kept_after_dedupe": len(kept),
                "rejected": quality_report["rejected_count"],
                "duplicate_dropped": quality_report["duplicate_dropped_count"],
                "duplicate_groups": len(dedupe_report["duplicate_groups"]),
                "manual_review_queue": queue_count,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
