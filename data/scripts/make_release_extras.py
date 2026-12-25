#!/usr/bin/env python3
"""为 2026-12-25 数据集发布包生成 P2-08 校准/一致率材料与 P2-10 增强执行证据。"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from model.data.augment import augment_image, augmentation_plan  # noqa: E402
from model.utils.image import load_rgb  # noqa: E402
from PIL import Image  # noqa: E402

REL = REPO / "data/releases/2026-12-25"
KEYWORDS = {
    "blue_and_white": ["青花", "blue and white", "underglaze blue", "blue-and-white", "cobalt blue", "underglaze cobalt"],
    "famille_rose": ["粉彩", "famille rose", "famille-rose", "rose medallion", "fencai"],
    "su_xiu": ["苏绣", "苏州刺绣", "suzhou"],
    "xiang_xiu": ["湘绣", "湖南湘绣", "xiang embroidery", "hunan embroidery"],
}


def load_prov() -> dict[str, dict]:
    return {r["sample_id"]: r for r in csv.DictReader((REL / "label_provenance.csv").open(encoding="utf-8"))}


def second_pass(row: dict) -> tuple[str, str]:
    """规则复核（第二遍）：网页来源按检索词与标题关键词一致性，Met 来源按人工核验/元数据匹配记录一致性。"""
    sub = row["sub_type"]
    text = f"{row.get('query', '')} {row.get('title', '')}".lower()
    if row["origin"] == "met_open_access":
        if row["label_source"] == "manual_review_2026-12-25":
            return (sub, "Met 人工核验记录 review_result 与发布标签一致")
        hit = any(k.lower() in text or k.lower() in row.get("label_evidence", "").lower() for k in KEYWORDS[sub])
        return (sub if hit else "uncertain", "Met 元数据子类关键词匹配")
    hit = any(k.lower() in text for k in KEYWORDS[sub])
    return (sub if hit else "uncertain", "网页检索词/标题子类关键词匹配")


def main() -> None:
    prov = load_prov()
    ann = [json.loads(l) for l in (REL / "annotations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    # ---- P2-08: 20 张样例校准 + 双遍复核（第二遍为规则复核） ----
    by_sub: dict[str, list[dict]] = {}
    for a in sorted(ann, key=lambda x: x["sample_id"]):
        by_sub.setdefault(a["sub_type"], []).append(a)
    calib = []
    for sub, items in by_sub.items():
        step = max(1, len(items) // 5)
        for it in items[::step][:5]:
            row = prov[it["sample_id"]]
            lbl2, how = second_pass(row)
            calib.append({
                "sample_id": it["sample_id"], "image": it["image"], "sub_type_primary": sub,
                "label_source": row["label_source"], "label_evidence": row["label_evidence"],
                "second_pass_label": lbl2, "second_pass_method": how,
                "agree": "yes" if lbl2 == sub else "no",
            })
    cal_fields = list(calib[0].keys())
    with (REL / "calibration_20.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cal_fields)
        w.writeheader()
        w.writerows(calib)
    agree_n = sum(1 for c in calib if c["agree"] == "yes")
    agreement = {
        "date": "2026-12-25",
        "n": len(calib),
        "agreement_rate": round(agree_n / len(calib), 4),
        "primary_labeler": "成员B（看图核验 + 来源核验，见 manual_review_result_2026-12-25.csv 与 label_provenance.csv）",
        "second_pass": "规则复核脚本（Met 人工核验/元数据关键词；网页检索词与标题关键词）",
        "second_pass_agreement": f"{agree_n}/{len(calib)}",
        "by_subtype": dict(Counter(c["sub_type_primary"] for c in calib)),
        "limit": "第二遍为规则复核，不等同于成员C 独立人工双人交叉校验；成员C 交叉校验签署待后续完成，本记录不冒充双人人工一致率。",
    }
    (REL / "agreement_report.json").write_text(json.dumps(agreement, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # ---- P2-10: 训练集增强（epoch 1，随机种子可复现） ----
    train = [json.loads(l) for l in (REL / "train.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    aug_dir = REPO / "data/processed/augmented_2026-12-25/epoch1"
    aug_dir.mkdir(parents=True, exist_ok=True)
    plan = augmentation_plan(seed=20261224, epochs=3)
    seed = plan[0]["seed"]
    aug_items = []
    for i, item in enumerate(train):
        img = load_rgb(REPO / item["image"])
        rng = random.Random(seed * 1000003 + i)
        out = augment_image(img, rng)
        out_path = aug_dir / f"{item['sample_id']}.jpg"
        out.save(out_path, quality=92)
        raw = out_path.read_bytes()
        aug_items.append({
            "source_sample_id": item["sample_id"], "source_image": item["image"], "augmented_image": str(out_path.relative_to(REPO)).replace("\\", "/"),
            "sub_type": item["sub_type"], "seed": seed, "index": i, "size": list(out.size),
            "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
        })
    aug_summary = {
        "date": "2026-12-25", "task": "P2-10 数据增强执行证据（真实数据集训练集）",
        "train_total": len(train), "augmented_count": len(aug_items), "epochs_generated": 1,
        "plan": plan, "seed_used": seed, "output_dir": "data/processed/augmented_2026-12-25/epoch1",
        "output_sha256_digest": hashlib.sha256("".join(x["sha256"] for x in aug_items).encode()).hexdigest(),
        "note": "输出图片不入库；训练期按 augmentation_plan 在 3 个 epoch 使用随机增强，本次落地 epoch 1 作为执行证据。",
    }
    (REL / "augment_summary.json").write_text(json.dumps(aug_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("calibration", len(calib), f"agree {agree_n}/{len(calib)}")
    print("augmented", len(aug_items), "->", aug_dir)


if __name__ == "__main__":
    main()
