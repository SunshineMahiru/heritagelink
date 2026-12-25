#!/usr/bin/env python3
"""构建 2026-12-25 真实数据集发布包（P2-02/P2-03/P2-06~P2-09 收口）。

输入：
- Met Open Access 陶瓷候选与 2026-12-25 人工核验结果（data/met_open_access/）
- 公开网页补采清单（data/web_sources/：Bing 与 360 图片搜索）
处理：逐池做质量过滤与 dHash 去重（复用 model.data.pipeline），
      按目标数量（青花 150、粉彩 150、苏绣 150、湘绣 100）选取样本，
      写出 annotations.jsonl，并调用 build_dataset 生成 train/validation/test 与划分清单。
输出：data/releases/2026-12-25/（仅元数据与清单，不含图片二进制）。

用法（仓库根目录）：
  python data/scripts/build_dataset_release.py --release-date 2026-12-25
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from model.data.pipeline import build_dataset, filter_and_dedupe  # noqa: E402

TARGETS = {"blue_and_white": 150, "famille_rose": 150, "su_xiu": 150, "xiang_xiu": 100}
DATE = "2026-12-25"


def load_met() -> tuple[list[dict], list[dict]]:
    rows = [json.loads(line) for line in (REPO / "data/met_open_access/met_ceramic_candidates_2026-12-24.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    review = {r["object_id"]: r for r in csv.DictReader((REPO / "data/met_open_access/manual_review_result_2026-12-25.csv").open(encoding="utf-8"))}
    accepted, rejected = [], []
    for r in rows:
        dl = r.get("download") or {}
        if not str(dl.get("status", "")).startswith("downloaded"):
            continue
        local = str(dl.get("local_path") or "")
        if not local or not (REPO / local).is_file():
            continue
        oid = str(r["object_id"])
        sub = None
        source = ""
        evidence = ""
        if r.get("match_status") == "confirmed_candidate":
            sub, source, evidence = r["subclass"], "met_metadata_match", str(r.get("match_evidence") or "")
        elif oid in review:
            res = review[oid]["review_result"]
            if res == "confirmed_blue_and_white":
                sub = "blue_and_white"
            elif res == "confirmed_famille_rose":
                sub = "famille_rose"
            if sub:
                source, evidence = "manual_review_2026-12-25", str(review[oid]["notes"])
            else:
                rejected.append({"object_id": oid, "review_result": res, "notes": review[oid]["notes"]})
        if not sub:
            continue
        sid = f"ceramic-{r['subclass']}-{r['object_id']}" if r["subclass"] == sub else f"ceramic-{sub}-{r['object_id']}"
        # 统一 sample_id 稳定性：使用审核后子类
        sid = f"ceramic-{sub}-{r['object_id']}"
        accepted.append({
            "sample_id": sid, "image": local, "craft_type": "ceramic", "sub_type": sub, "style_tags": [],
            "origin": "met_open_access", "origin_detail": "Met Open Access 2026-12-24 采集",
            "label_source": source, "label_evidence": evidence, "source_url": r.get("object_url", ""),
            "page_url": r.get("object_url", ""), "license": "CC0 1.0 Universal (Met Open Access)",
            "collected_at": r.get("collected_at", "2026-12-24"), "sha256": dl.get("sha256", ""),
            "title": r.get("title", ""), "query": "",
        })
    return accepted, rejected


def load_web() -> list[dict]:
    items: dict[str, dict] = {}
    for pattern in ("*_web_candidates_2026-12-25.jsonl", "*_360_candidates_2026-12-25.jsonl"):
        for path in sorted((REPO / "data/web_sources").glob(pattern)):
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                if not (REPO / r["local_path"]).is_file():
                    continue
                key = r["local_path"]
                if key in items:
                    continue
                items[key] = {
                    "sample_id": r["sample_id"], "image": r["local_path"], "craft_type": r["craft_type"],
                    "sub_type": r["sub_type"], "style_tags": [], "origin": "web_search",
                    "origin_detail": "360 图片" if "360" in path.name else "Bing 图片",
                    "label_source": "web_search_query", "label_evidence": f"query={r.get('query', '')}; title={r.get('title', '')[:80]}",
                    "source_url": r.get("image_url", ""), "page_url": r.get("page_url", ""),
                    "license": r.get("license", ""), "collected_at": r.get("collected_at", DATE),
                    "sha256": r.get("sha256", ""), "title": r.get("title", ""), "query": r.get("query", ""),
                }
    # 按 local_path 排序保证确定性
    return [items[k] for k in sorted(items)]


def keep_pool(samples: list[dict]) -> list[dict]:
    if not samples:
        return []
    kept, _q, _d = filter_and_dedupe(samples, REPO)
    kept_ids = {k.sample_id for k in kept}
    return [s for s in samples if s["sample_id"] in kept_ids]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--release-date", default=DATE)
    ap.add_argument("--seed", type=int, default=20261214)
    args = ap.parse_args()
    rel = REPO / "data/releases" / args.release_date
    rel.mkdir(parents=True, exist_ok=True)

    met, met_rejected = load_met()
    met_kept = keep_pool(met)
    web = load_web()
    web_kept = keep_pool(web)
    pools = {
        "met": Counter(x["sub_type"] for x in met_kept),
        "web": Counter(x["sub_type"] for x in web_kept),
    }
    print("pools", dict(pools))

    selected: list[dict] = []
    surplus: dict[str, list[dict]] = {sub: [] for sub in TARGETS}
    for sub, target in TARGETS.items():
        # Met 优先（元数据/人工核验更可靠）
        met_sub = sorted([x for x in met_kept if x["sub_type"] == sub], key=lambda x: x["sample_id"])
        take_met = met_sub[:target]
        need = target - len(take_met)
        # 网页补足：按图像短边降序（更高清优先），sample_id 升序保证确定性
        web_sub = [x for x in web_kept if x["sub_type"] == sub]

        def dims(x: dict) -> tuple:
            from PIL import Image
            try:
                with Image.open(REPO / x["image"]) as im:
                    w, h = im.size
                return (-min(w, h), x["sample_id"])
            except Exception:  # noqa: BLE001
                return (0, x["sample_id"])

        web_sub.sort(key=dims)
        take_web = web_sub[:need]
        surplus[sub] = web_sub[need:]
        print(sub, "target", target, "met", len(take_met), "web_needed", need, "web_available", len(web_sub))
        if len(take_web) < need:
            raise SystemExit(f"{sub} 网页素材不足：缺 {need - len(take_web)}")
        selected.extend(take_met + take_web)

    # 跨池合并去重后若有个别样本被合并（如网页与 Met 同图），从剩余池补足到目标数
    for _ in range(20):
        kept_selected = keep_pool(selected)
        counts = Counter(x["sub_type"] for x in kept_selected)
        deficits = {sub: TARGETS[sub] - counts.get(sub, 0) for sub in TARGETS}
        deficits = {sub: d for sub, d in deficits.items() if d > 0}
        if not deficits:
            selected = kept_selected
            break
        for sub, d in deficits.items():
            add = surplus[sub][:d]
            surplus[sub] = surplus[sub][d:]
            if len(add) < d:
                raise SystemExit(f"{sub} 去重后补足素材不足：缺 {d - len(add)}")
            selected.extend(add)
    else:
        raise SystemExit("补足循环未收敛")
    assert len(selected) == sum(TARGETS.values())

    # 写 annotations（先临时文件再 build_dataset）
    annotations = rel / "annotations.jsonl"
    with annotations.open("w", encoding="utf-8", newline="\n") as f:
        for s in selected:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    manifest = build_dataset(REPO, rel, annotations_path=annotations, seed=args.seed, ratios=(0.7, 0.15, 0.15))
    manifest.update({
        "release_date": args.release_date,
        "dataset_version": f"dataset-2026-12-25",
        "targets": TARGETS,
        "met_accepted_after_dedupe": dict(pools["met"]),
        "web_surplus_available_after_dedupe": dict(pools["web"]),
        "met_review_rejected_count": len(met_rejected),
    })
    (rel / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 来源追溯表
    trace = rel / "label_provenance.csv"
    fields = ["sample_id", "craft_type", "sub_type", "origin", "origin_detail", "label_source", "label_evidence", "title", "query", "source_url", "page_url", "license", "collected_at", "image", "sha256"]
    with trace.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(selected)

    # Met 审核拒绝明细（供审计）
    rej = rel / "met_review_rejected.csv"
    with rej.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["object_id", "review_result", "notes"], extrasaction="ignore")
        w.writeheader()
        w.writerows(met_rejected)

    print(json.dumps({k: manifest[k] for k in ("total_kept", "by_sub_type", "splits", "targets")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
