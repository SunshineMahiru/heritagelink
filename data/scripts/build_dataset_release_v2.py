#!/usr/bin/env python3
"""基于 2026-12-26 成员B 人工看图复核重建数据集发布包（P2-08/P2-03 标签清洗与风格标注）。

输入：
- ``data/releases/2026-12-25/annotations.jsonl``：上一版 550 张清单（Met Open Access 152 + 公开网页 398）；
- ``data/web_sources/*.jsonl``：网页候选池（含未入选候选，用于补足）；
- ``data/releases/2026-12-26/web_label_review_2026-12-26.csv``：398 张网页样本逐张人工复核结论
  （keep / reject / backfill_accept，含剔除原因）；
- ``data/releases/2026-12-26/style_tags_2026-12-26.csv``：550 张风格标签（成员B 看图粗粒度单标注）。

处理：
1. Met 152 张保持上一版子类标签不变；
2. 网页 398 张按人工复核结论保留/剔除，剔除名额由候选池补足（每个子类补足至 150/150/150/100）；
3. 合并风格标签，写出 annotations.jsonl 后调用 ``model.data.pipeline.build_dataset`` 重新做质量过滤、
   dHash 去重与分层划分（seed=20261214，70/15/15）；
4. 写出 manifest.json、label_provenance.csv、SHA256SUMS 与变更记录 README。

用法（仓库根目录）：
  python data/scripts/build_dataset_release_v2.py --release-date 2026-12-26
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from build_dataset_release import TARGETS, load_web

from model.data.pipeline import build_dataset

OLD_RELEASE = REPO / "data/releases/2026-12-25"
DATE = "2026-12-26"

PROV_FIELDS = [
    "sample_id",
    "craft_type",
    "sub_type",
    "origin",
    "origin_detail",
    "label_source",
    "label_evidence",
    "title",
    "query",
    "source_url",
    "page_url",
    "license",
    "collected_at",
    "image",
    "sha256",
    "sub_type_review",
    "style_tags",
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--release-date", default=DATE)
    ap.add_argument("--seed", type=int, default=20261214)
    args = ap.parse_args()
    rel = REPO / "data/releases" / args.release_date

    old_ann = [
        json.loads(line)
        for line in (OLD_RELEASE / "annotations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    review = list(csv.DictReader((rel / "web_label_review_2026-12-26.csv").open(encoding="utf-8")))
    style_rows = list(csv.DictReader((rel / "style_tags_2026-12-26.csv").open(encoding="utf-8")))
    style = {r["sample_id"]: [t for t in r["style_tags"].split(";") if t] for r in style_rows}

    reject_ids = {r["sample_id"] for r in review if r["decision"] == "reject"}
    backfill_ids = [r["sample_id"] for r in review if r["decision"] == "backfill_accept"]

    met = [a for a in old_ann if a["origin"] == "met_open_access"]
    web_old = [a for a in old_ann if a["origin"] == "web_search"]
    web_keep = [a for a in web_old if a["sample_id"] not in reject_ids]
    surplus = {x["sample_id"]: x for x in load_web()}
    web_backfill = []
    for sid in backfill_ids:
        if sid not in surplus:
            raise SystemExit(f"补足样本不在候选池：{sid}")
        item = dict(surplus[sid])
        item["sub_type_review"] = "backfill_selected_2026-12-26"
        web_backfill.append(item)
    for a in web_keep:
        a["sub_type_review"] = "visual_review_keep_2026-12-26"

    selected = met + web_keep + web_backfill
    for a in selected:
        if a["sample_id"] not in style:
            raise SystemExit(f"缺少风格标注：{a['sample_id']}")
        a["style_tags"] = style[a["sample_id"]]
        a["style_annotation"] = "member_b_visual_2026-12-26"

    counts = Counter(a["sub_type"] for a in selected)
    if dict(counts) != TARGETS:
        raise SystemExit(f"子类数量不符：{dict(counts)} vs {TARGETS}")

    annotations = rel / "annotations.jsonl"
    with annotations.open("w", encoding="utf-8", newline="\n") as f:
        for a in selected:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")

    manifest = build_dataset(REPO, rel, annotations_path=annotations, seed=args.seed, ratios=(0.7, 0.15, 0.15))
    tag_counts: dict[str, Counter] = {}
    for a in selected:
        tag_counts.setdefault(a["craft_type"], Counter()).update(a["style_tags"])
    review_summary = Counter((r["sub_type"], r["decision"]) for r in review)
    manifest.update(
        {
            "dataset_version": f"dataset-{args.release_date}",
            "release_date": args.release_date,
            "targets": TARGETS,
            "supersedes": "dataset-2026-12-25",
            "origin_counts": dict(Counter(a["origin"] for a in selected)),
            "web_label_review_2026_12_26": {
                "reviewed_original_web": len(web_old),
                "kept_original": len(web_keep),
                "rejected_original": len(reject_ids),
                "backfilled_from_candidates": len(web_backfill),
                "by_sub_type": {
                    sub: {
                        "keep": review_summary[(sub, "keep")],
                        "reject": review_summary[(sub, "reject")],
                        "backfill_accept": review_summary[(sub, "backfill_accept")],
                    }
                    for sub in TARGETS
                },
                "met_unchanged_note": "Met Open Access 152 张子类标签保持 2026-12-25 版本不变（本轮仅清洗网页 398 张）",
            },
            "style_tags_2026_12_26": {
                "annotated": len(selected),
                "non_empty": sum(1 for a in selected if a["style_tags"]),
                "by_craft": {k: dict(sorted(v.items())) for k, v in tag_counts.items()},
                "method": "成员B 单标注员看图粗粒度多标签标注；非双人签署，未做人工一致率",
            },
        }
    )
    (rel / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with (rel / "label_provenance.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=PROV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for a in selected:
            row = dict(a)
            row["style_tags"] = ";".join(a["style_tags"])
            w.writerow(row)

    files = sorted(p.name for p in rel.iterdir() if p.is_file() and p.name not in {"SHA256SUMS"})
    (rel / "SHA256SUMS").write_text("".join(f"{_sha256(rel / name)}  {name}\n" for name in files), encoding="utf-8")

    print(
        json.dumps(
            {
                "total_kept": manifest["total_kept"],
                "by_sub_type": manifest["by_sub_type"],
                "splits": manifest["splits"],
                "web_review": manifest["web_label_review_2026_12_26"]["by_sub_type"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
