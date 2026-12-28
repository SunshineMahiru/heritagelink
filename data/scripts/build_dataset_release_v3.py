#!/usr/bin/env python3
"""构建 2026-12-28 数据集发布包（v3：剔除 40 张已裁决问题样本 + 人工目视复核补足）。

审计依据（2026-12-28 队长审计基准 B-DT-04 / B-DT-07）：
- 以成员B 已确认的 39 个问题样本（7 仿画/材质不可确认 + 1 Met 金属错标 53775 +
  30 Met 非纯青花边界 + 1 湘绣弱来源 W39）加 1 张疑似错标 `3b965e1bd82d` 为排除清单；
- 从 v2 之后剩余网页候选池中按子类等量补足（青花 31、苏绣 3、湘绣 6，粉彩 0），
  补足样本由成员B 逐张看图复核并在 `refill_review_2026-12-28.csv` 留痕；
- 合并后按同一 seed=20261214 重新分层划分（70/15/15），不沿用旧划分、不针对模型预测挑样本；
- 输出排除清单、补足复核表、演示用 Met CC0 白名单（121 张）与 SHA256SUMS。

用法（仓库根目录）：
  python data/scripts/build_dataset_release_v3.py --release-date 2026-12-28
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
from build_dataset_release_v2 import PROV_FIELDS
from model.data.pipeline import build_dataset

V2_RELEASE = REPO / "data/releases/2026-12-26"
DEFAULT_DATE = "2026-12-28"

# ---------------------------------------------------------------------------
# 排除清单（40 条）：sample_id -> (reason_category, reason_detail, decision_source)
# ---------------------------------------------------------------------------
MET_BOUNDARY = {
    "42394": "绿彩龙纹罐（非青花釉彩）",
    "42515": "斗彩鸡缸杯样式（非典型青花）",
    "42543": "五彩人物盘",
    "42549": "五彩鱼藻罐",
    "45900": "粉彩/五彩花鸟瓶",
    "46358": "五彩人物盘",
    "46447": "五彩花鸟盘",
    "46754": "酱地描金寿字碗",
    "46780": "五彩人物花觚",
    "47652": "绿地粉彩碗",
    "47717": "素三彩/粉彩人物杯",
    "47733": "斗彩/五彩盘",
    "47734": "粉彩鱼藻盘",
    "48375": "青釉碗",
    "48446": "灰釉刻花盘",
    "48848": "粉彩人物碗",
    "50779": "粉彩/斗彩花杯",
    "51200": "五彩/粉彩鸡纹盘",
    "52869": "粉彩花杯",
    "53854": "灰釉刻花碗（原人工核验确认项，复核改判边界）",
    "76452": "五彩/粉彩人物故事瓶",
    "42203": "蓝地白花花卉瓶（边界）",
    "42338": "青花釉里红/加红彩龙凤纹瓶（边界）",
    "46318": "青花釉里红诗文叶形盘（边界，W09）",
    "46722": "青花瓷杆毛笔（文具非器皿，边界）",
    "47564": "墨彩/灰黑花鸟盘（边界）",
    "48173": "蓝地白花/蓝釉瓶（边界）",
    "48280": "蓝釉+青花混合瓶（边界）",
    "50951": "墨彩/灰调荷塘诗文盘（边界）",
    "77324": "模糊残片（Shard，边界）",
}

IMITATION = {
    "embroidery-xiang_xiu-fef145103a8a": "W06：秋叶枝条插画/水彩质感，未见绣线绣绷，材质不可确认",
    "embroidery-xiang_xiu-f7a3325dc811": "W07：水墨荷花并有题款书法，纸本画形态，非绣品",
    "embroidery-su_xiu-add6e6e8fcb9": "W14：紫色牡丹呈数字插画/渲染质感，无绣线或织物细节",
    "embroidery-su_xiu-10711598fbd4": "W15：瓶插粉牡丹插画/渲染质感，无法确认绣品实物",
    "embroidery-xiang_xiu-ce66aa556fa9": "W32：孔雀题款纸本画（7788 水印），非绣品",
    "embroidery-xiang_xiu-d181ce09fab8": "W34：荷花题款纸本画，非绣品",
    "embroidery-su_xiu-4980eb413d08": "K18：孔雀绣屏实拍，第二标注员判纸本画/未见绣线质感，列为材质边界",
}

EXCLUSIONS: dict[str, tuple[str, str, str]] = {}
for oid, detail in MET_BOUNDARY.items():
    EXCLUSIONS[f"ceramic-blue_and_white-{oid}"] = (
        "met_boundary_non_pure_blue_and_white",
        detail,
        "Day12 成员B Met blue_and_white 113 张逐张复核（2026-12-26）",
    )
EXCLUSIONS["ceramic-blue_and_white-53775"] = (
    "met_mislabel_metal_object",
    "W26：金属（锡/铜）带座盖炉/罐，Met 元数据关键词误命中，非陶瓷器物",
    "Day13 G-01 分歧处置采纳成员C 判定（2026-12-27）",
)
for sid, detail in IMITATION.items():
    EXCLUSIONS[sid] = (
        "imitation_or_material_unverifiable",
        detail,
        "Day13 G-01 分歧处置/材质边界清单（2026-12-27）",
    )
EXCLUSIONS["embroidery-xiang_xiu-c6c9ff213107"] = (
    "weak_source_evidence",
    "W39：蓝色花卉刺绣片，来源标题泛化「四大名绣」无湘绣专指，列为弱来源证据",
    "Day13 G-01 分歧处置（2026-12-27）",
)
EXCLUSIONS["embroidery-xiang_xiu-3b965e1bd82d"] = (
    "suspect_mislabel_su_xiu",
    "标题「湘绣：精美苏绣·插屏 小猫戏蝶」明写苏绣且画面为苏绣猫屏，系湘绣检索词误命中",
    "Day12 15 张错分样本复核（2026-12-26）",
)

REVIEWER = "成员B"
REVIEWED_AT = "2026-12-28"
EVIDENCE_REF = "docs/research/Day13-成员B-P2-08一致率分歧处置与共签记录-2026-12-27.md"

# ---------------------------------------------------------------------------
# 补足清单（40 条）：sample_id -> (style_tags, visual_note)
# 编号与 `refill_review_2026-12-28.csv` 的 review_index 对应（按子类从 1 起）。
# ---------------------------------------------------------------------------
TP, FW, ANTIQUE = "traditional_pattern", "functional_ware", "antique_replica"
TT, RD, DS = "traditional_theme", "realistic_delicate", "double_sided"
REFILLS: dict[str, tuple[list[str], str]] = {
    # 青花 31（v1.1 风格口径：瓶/尊不标 functional_ware；盘/碗/壶/罐/缸标 functional_ware）
    "ceramic-blue_and_white-765f84020e9e": ([TP], "青花瓷龙纹落地瓶，单一器物实拍，传统纹样清晰"),
    "ceramic-blue_and_white-7f08ca5cdd91": ([TP], "青花瓷瓶，白底青花缠枝莲纹，单一器物"),
    "ceramic-blue_and_white-c8fa4f2c9d21": ([TP], "青花瓷瓶，传统纹样满工，单一器物"),
    "ceramic-blue_and_white-d6ad1863bd51": ([TP, ANTIQUE], "青花瓷瓶，来源标题含「仿古」，按风格规则另标仿古复原"),
    "ceramic-blue_and_white-ff2c11b4a79e": ([TP], "青花瓷瓶局部，白底青花缠枝纹"),
    "ceramic-blue_and_white-4056063d0591": ([TP], "青花葫芦瓶，传统缠枝纹"),
    "ceramic-blue_and_white-45569ca407f3": ([TP], "青花瓷瓶，青花莲纹，实拍"),
    "ceramic-blue_and_white-c9ec507e1f2d": ([TP], "青花瓷瓶，白底青花纹饰"),
    "ceramic-blue_and_white-8ffc33695783": ([TP], "青花瓷瓶，传统花卉纹"),
    "ceramic-blue_and_white-55add138a890": ([TP], "青花瓷瓶，青花莲纹满工"),
    "ceramic-blue_and_white-5affac6a9870": ([TP], "青花瓷瓶，青花花卉纹"),
    "ceramic-blue_and_white-6848db1e9c5b": ([TP], "青花瓷瓶，暗背景实拍"),
    "ceramic-blue_and_white-9222fa5d5db0": ([TP, FW], "青花瓷盘，盘形日用器皿"),
    "ceramic-blue_and_white-93eabfd0bd23": ([TP, FW], "青花瓷盘，正面纹饰清晰"),
    "ceramic-blue_and_white-9428c644fb85": ([TP], "青花瓷梅瓶，青绿山水纹"),
    "ceramic-blue_and_white-96b9e65816f6": ([TP], "青花瓷瓶，青花人物/花鸟纹"),
    "ceramic-blue_and_white-9785d68ce12c": ([TP], "青花瓷瓶，白底缠枝花卉"),
    "ceramic-blue_and_white-9a154a59d5bb": ([TP], "青花瓷瓶，青花缠枝纹"),
    "ceramic-blue_and_white-a0768ac7595d": ([TP, FW], "青花瓷罐，带盖，传统缠枝纹"),
    "ceramic-blue_and_white-a4a6bc42cf48": ([TP], "青花瓷瓶，暗背景实拍"),
    "ceramic-blue_and_white-a9e0cd7c6bd3": ([TP, FW], "青花瓷碗，外壁青花纹饰"),
    "ceramic-blue_and_white-ac5b39224060": ([TP], "青花瓷瓶，传统纹饰"),
    "ceramic-blue_and_white-ad1f711be32d": ([TP], "青花瓷瓶，摆拍清晰"),
    "ceramic-blue_and_white-b2e1ff1f1de9": ([TP], "青花葫芦瓶，单一器物"),
    "ceramic-blue_and_white-b484066435fd": ([TP, FW], "青花瓷壶，茶具器型"),
    "ceramic-blue_and_white-b77a2cdc1ff9": ([TP], "青花瓷瓶，青花莲纹"),
    "ceramic-blue_and_white-b828add37eec": ([TP], "青花瓷瓶，暗背景实拍"),
    "ceramic-blue_and_white-c1306b15d877": ([TP, FW], "青花瓷罐，传统花卉纹"),
    "ceramic-blue_and_white-c73eb1a72b1c": ([TP, FW], "青花瓷盘，正面缠枝纹"),
    "ceramic-blue_and_white-cc71c028b4af": ([TP, FW], "青花瓷罐，单一器物实拍"),
    "ceramic-blue_and_white-cf185a4a69d3": ([TP, FW], "青花瓷缸/罐，传统山水纹"),
    # 苏绣 3
    "embroidery-su_xiu-2dd21482feaf": ([TT, RD, DS], "双面绣屏风/团扇·玉兰小鸟，工笔写实花鸟，屏风形制"),
    "embroidery-su_xiu-5d90b96e3c38": ([TT, RD, DS], "苏绣双面绣荷花台屏，写实荷花，台屏带底座形制"),
    "embroidery-su_xiu-615833ebab58": ([TT, RD, DS], "苏绣双面绣猫座屏，写实猫题材，座屏形制"),
    # 湘绣 6
    "embroidery-xiang_xiu-98aef951181a": ([TT, RD, DS], "湘绣圆形花鸟座屏，写实花鸟，圆屏带底座形制"),
    "embroidery-xiang_xiu-a3d533de03ed": ([TT, RD, DS], "湘绣花鸟大座屏（博物馆展陈照片，单一作品），写实花鸟"),
    "embroidery-xiang_xiu-ab1329b2d619": ([TT, RD, DS], "湘绣双面绣金凤牡丹圆屏，写实花鸟，圆屏带底座形制"),
    "embroidery-xiang_xiu-c3c77f959187": ([TT, RD, DS], "湘绣圆屏花鸟台屏，写实花鸟，圆屏带底座形制"),
    "embroidery-xiang_xiu-9012c9f14bd2": ([TT, RD], "创汇时期湘绣花开富贵横幅挂屏，写实牡丹；挂屏非座屏/团扇形制，不标双面绣"),
    "embroidery-xiang_xiu-777a062e2223": ([TT, RD, DS], "湘绣圆屏兰草小鸟，写实花鸟，圆屏带底座形制"),
}

EXCLUSION_FIELDS = [
    "sample_id",
    "object_id",
    "sub_type",
    "origin",
    "split_v2",
    "reason_category",
    "reason_detail",
    "decision_source",
    "evidence_ref",
]
REFILL_FIELDS = [
    "review_index",
    "sample_id",
    "sub_type",
    "image",
    "title",
    "query",
    "source_url",
    "page_url",
    "style_tags",
    "reviewer",
    "reviewed_at",
    "review_result",
    "visual_note",
]
WHITELIST_FIELDS = [
    "sample_id",
    "object_id",
    "sub_type",
    "title",
    "met_object_url",
    "page_url",
    "license",
    "image",
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--release-date", default=DEFAULT_DATE)
    ap.add_argument("--seed", type=int, default=20261214)
    args = ap.parse_args()
    rel = REPO / "data/releases" / args.release_date
    rel.mkdir(parents=True, exist_ok=True)

    v2_ann = _load_jsonl(V2_RELEASE / "annotations.jsonl")
    v2_by_id = {a["sample_id"]: a for a in v2_ann}
    missing_excl = sorted(set(EXCLUSIONS) - set(v2_by_id))
    if missing_excl:
        raise SystemExit(f"排除样本不在 v2 发布包中：{missing_excl}")
    if len(EXCLUSIONS) != 40:
        raise SystemExit(f"排除清单应为 40 条，当前 {len(EXCLUSIONS)}")

    split_v2: dict[str, str] = {}
    for name in ("train", "validation", "test"):
        for row in _load_jsonl(V2_RELEASE / f"{name}.jsonl"):
            split_v2[row["sample_id"]] = name

    with (rel / f"exclusion_list_{args.release_date}.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=EXCLUSION_FIELDS)
        writer.writeheader()
        for sid in sorted(EXCLUSIONS, key=lambda s: (v2_by_id[s]["sub_type"], s)):
            category, detail, source = EXCLUSIONS[sid]
            item = v2_by_id[sid]
            writer.writerow(
                {
                    "sample_id": sid,
                    "object_id": sid.rsplit("-", 1)[-1] if item["origin"] == "met_open_access" else "",
                    "sub_type": item["sub_type"],
                    "origin": item["origin"],
                    "split_v2": split_v2.get(sid, ""),
                    "reason_category": category,
                    "reason_detail": detail,
                    "decision_source": source,
                    "evidence_ref": EVIDENCE_REF if item["origin"] == "web_search" else "Day12 复核记录（2026-12-26）",
                }
            )

    remaining = [a for a in v2_ann if a["sample_id"] not in EXCLUSIONS]
    removed_counts = Counter(v2_by_id[s]["sub_type"] for s in EXCLUSIONS)
    need = {sub: TARGETS[sub] - sum(1 for a in remaining if a["sub_type"] == sub) for sub in TARGETS}
    if need != {"blue_and_white": 31, "famille_rose": 0, "su_xiu": 3, "xiang_xiu": 6}:
        raise SystemExit(f"补足需求与预期不符：{need}")

    pool_by_id = {item["sample_id"]: item for item in load_web()}
    v2_ids = set(v2_by_id)
    refill_selected: list[dict] = []
    refill_for_csv: list[dict] = []
    refill_counter: Counter[str] = Counter()
    for sid, (style_tags, note) in REFILLS.items():
        if sid not in pool_by_id:
            raise SystemExit(f"补足样本不在候选池：{sid}")
        if sid in v2_ids or sid in EXCLUSIONS:
            raise SystemExit(f"补足样本与 v2/排除清单冲突：{sid}")
        item = dict(pool_by_id[sid])
        sub = item["sub_type"]
        refill_counter[sub] += 1
        item["sub_type_review"] = f"v3_visual_refill_{REVIEWED_AT.replace('-', '_')}"
        item["style_tags"] = list(style_tags)
        item["style_annotation"] = f"member_b_visual_{REVIEWED_AT.replace('-', '_')}"
        refill_selected.append(item)
        refill_for_csv.append(
            {
                "review_index": f"{sub}-{refill_counter[sub]:02d}",
                "sample_id": sid,
                "sub_type": sub,
                "image": item["image"],
                "title": item["title"],
                "query": item["query"],
                "source_url": item["source_url"],
                "page_url": item["page_url"],
                "style_tags": ";".join(style_tags),
                "reviewer": REVIEWER,
                "reviewed_at": REVIEWED_AT,
                "review_result": "accepted_visual_review",
                "visual_note": note,
            }
        )
    refill_actual = Counter(item["sub_type"] for item in refill_selected)
    if dict(refill_actual) != {k: v for k, v in need.items() if v}:
        raise SystemExit(f"补足数量与需求不符：{dict(refill_actual)} vs {need}")

    with (rel / f"refill_review_{args.release_date}.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=REFILL_FIELDS)
        writer.writeheader()
        writer.writerows(refill_for_csv)

    selected = remaining + refill_selected
    counts = Counter(a["sub_type"] for a in selected)
    if dict(counts) != TARGETS:
        raise SystemExit(f"子类数量不符：{dict(counts)} vs {TARGETS}")

    annotations = rel / "annotations.jsonl"
    with annotations.open("w", encoding="utf-8", newline="\n") as f:
        for a in selected:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")

    manifest = build_dataset(REPO, rel, annotations_path=annotations, seed=args.seed, ratios=(0.7, 0.15, 0.15))
    if manifest["total_kept"] != 550:
        raise SystemExit(
            f"质量过滤/去重后有 {manifest['total_kept']} 条（预期 550）："
            f"rejected={manifest['quality_report']['rejected']} "
            f"dup={manifest['quality_report']['duplicate_dropped_count']}"
        )
    if manifest["by_sub_type"] != dict(sorted(TARGETS.items())):
        raise SystemExit(f"划分后子类数量不符：{manifest['by_sub_type']}")

    tag_counts: dict[str, Counter] = {}
    for a in selected:
        tag_counts.setdefault(a["craft_type"], Counter()).update(a["style_tags"])
    excl_categories = Counter(v[0] for v in EXCLUSIONS.values())
    manifest.update(
        {
            "dataset_version": f"dataset-{args.release_date}",
            "release_date": args.release_date,
            "supersedes": "dataset-2026-12-26",
            "targets": TARGETS,
            "origin_counts": dict(Counter(a["origin"] for a in selected)),
            "exclusions_from_v2": {
                "total": len(EXCLUSIONS),
                "by_category": dict(sorted(excl_categories.items())),
                "by_sub_type": dict(sorted(removed_counts.items())),
                "by_split_v2": dict(sorted(Counter(split_v2[s] for s in EXCLUSIONS).items())),
                "file": f"exclusion_list_{args.release_date}.csv",
                "note": "排除样本统计 39 项已裁决问题 + 3b965e1bd82d 疑似错标；全部从 v3 三划分移除",
            },
            "refills": {
                "total": len(refill_selected),
                "by_sub_type": dict(sorted(refill_actual.items())),
                "method": f"成员B {REVIEWED_AT} 逐张看图目视复核（来源为 v2 之后剩余网页候选池，按 sample_id 排序筛选）",
                "file": f"refill_review_{args.release_date}.csv",
            },
            "style_tags": {
                "annotated": len(selected),
                "non_empty": sum(1 for a in selected if a["style_tags"]),
                "by_craft": {k: dict(sorted(v.items())) for k, v in tag_counts.items()},
                "method": "沿用 v2 成员B 单标注员标签；v3 新增 40 张按 v1.1 统一口径（看图形制/题材）由成员B 标注，非双人签署",
            },
            "demo_cc0_whitelist": {
                "file": f"demo_cc0_whitelist_{args.release_date}.csv",
                "count": 121,
                "note": "Met CC0 152 张扣除 30 张非纯青花边界与 1 张金属错标后 121 张（青花 82 + 粉彩 39）；39 张粉彩已于 2026-12-28 逐张材质复核均为瓷器",
            },
        }
    )
    (rel / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with (rel / "label_provenance.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=PROV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for a in selected:
            row = dict(a)
            row["style_tags"] = ";".join(a["style_tags"])
            writer.writerow(row)

    with (rel / f"style_tags_{args.release_date}.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["sample_id", "sub_type", "craft_type", "style_tags", "reviewer", "reviewed_at", "method"])
        writer.writeheader()
        for a in selected:
            is_new = a["sample_id"] in REFILLS
            writer.writerow(
                {
                    "sample_id": a["sample_id"],
                    "sub_type": a["sub_type"],
                    "craft_type": a["craft_type"],
                    "style_tags": ";".join(a["style_tags"]),
                    "reviewer": REVIEWER,
                    "reviewed_at": REVIEWED_AT if is_new else "2026-12-26",
                    "method": "v3_refill_visual_visual_note" if is_new else "v2_single_annotator_visual",
                }
            )

    whitelist = [a for a in selected if a["origin"] == "met_open_access"]
    if len(whitelist) != 121:
        raise SystemExit(f"演示 CC0 白名单应为 121 张，实际 {len(whitelist)}")
    with (rel / f"demo_cc0_whitelist_{args.release_date}.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=WHITELIST_FIELDS)
        writer.writeheader()
        for a in sorted(whitelist, key=lambda x: x["sample_id"]):
            writer.writerow(
                {
                    "sample_id": a["sample_id"],
                    "object_id": a["sample_id"].rsplit("-", 1)[-1],
                    "sub_type": a["sub_type"],
                    "title": a["title"],
                    "met_object_url": a["source_url"],
                    "page_url": a["page_url"],
                    "license": a["license"],
                    "image": a["image"],
                }
            )

    # 统一 LF 换行（含 build_dataset 用 write_text 写出的 JSON 报告与 csv.writer 默认 CRLF），
    # 与仓库 .gitattributes 的 data/releases/** text eol=lf 及跨平台 SHA256SUMS 保持一致。
    for path in rel.iterdir():
        if path.is_file() and path.name != "SHA256SUMS":
            raw = path.read_bytes()
            if b"\r\n" in raw:
                path.write_bytes(raw.replace(b"\r\n", b"\n"))

    files = sorted(p.name for p in rel.iterdir() if p.is_file() and p.name != "SHA256SUMS")
    (rel / "SHA256SUMS").write_bytes("".join(f"{_sha256(rel / name)}  {name}\n" for name in files).encode("utf-8"))

    print(
        json.dumps(
            {
                "total_kept": manifest["total_kept"],
                "by_sub_type": manifest["by_sub_type"],
                "splits": manifest["splits"],
                "origin_counts": manifest["origin_counts"],
                "exclusions": manifest["exclusions_from_v2"],
                "refills": manifest["refills"],
                "style_by_craft": manifest["style_tags"]["by_craft"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
