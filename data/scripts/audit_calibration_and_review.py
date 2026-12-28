#!/usr/bin/env python3
"""P2-08 校准集剔除与 Met 准入复核口径的只读审计脚本（B-DT-07 纠正依据）。

输出（默认写入 docs/testing/evidence/P2-08-calibration-audit-2026-12-28/）：
- calibration_excluded.csv：校准 20 张中被 v2 发布包剔除的样本逐条清单（由差集自动计算）；
- met_review_counts.json：175 行 Met 人工复核表的通过/拒绝与唯一 object_id 统计。

用法（仓库根目录）：
  python data/scripts/audit_calibration_and_review.py
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "docs/testing/evidence/P2-08-calibration-audit-2026-12-28"

# 成员C 盲评明细中的编号与说明（仅用于给剔除清单补充可读编码，不参与差集计算）
K_CODE = {
    "embroidery-xiang_xiu-85179f2c91d2": ("K01", "苗绣绣品（画面可见「苗绣」字样），非目标绣种"),
    "embroidery-su_xiu-29e1109888ea": ("K03", "手持耳饰文创营销图（带「绣宫苏绣文创」文字）"),
    "embroidery-xiang_xiu-b68f404b8f3e": ("K04", "湖泊山景风景照，非工艺作品"),
    "ceramic-blue_and_white-4d968483502a": ("K08", "青花装饰马摆件效果图/插画"),
    "embroidery-su_xiu-b4d1e1bb0bd7": ("K09", "双面绣座屏营销海报（带广告文字）"),
    "embroidery-xiang_xiu-32e9413f20ef": ("K13", "梯田/山地风景照"),
    "embroidery-su_xiu-0086e7627592": ("K20", "「名家精品 苏绣四臻」四联绣屏营销海报"),
    "embroidery-su_xiu-4980eb413d08": ("K18", "孔雀绣屏实拍，材质边界（2026-12-28 v3 排除清单）"),
}


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> int:
    cal = list(csv.DictReader((REPO / "data/releases/2026-12-25/calibration_20.csv").open(encoding="utf-8")))
    v1_ids = {a["sample_id"] for a in _jsonl(REPO / "data/releases/2026-12-25/annotations.jsonl")}
    v2_ids = {a["sample_id"] for a in _jsonl(REPO / "data/releases/2026-12-26/annotations.jsonl")}
    v3_ids = {a["sample_id"] for a in _jsonl(REPO / "data/releases/2026-12-28/annotations.jsonl")}

    cal_ids = [row["sample_id"] for row in cal]
    excluded_v2 = [sid for sid in cal_ids if sid not in v2_ids]
    kept_v2 = [sid for sid in cal_ids if sid in v2_ids]
    excluded_v3 = [sid for sid in cal_ids if sid not in v3_ids]
    if len(cal_ids) != 20 or len(excluded_v2) != 7 or len(kept_v2) != 13:
        raise SystemExit(f"校准集口径异常：total={len(cal_ids)} excluded_v2={len(excluded_v2)} kept_v2={len(kept_v2)}")

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "calibration_excluded.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["code", "sample_id", "sub_type_primary", "in_v1", "in_v2", "in_v3", "reason"])
        for sid in excluded_v2:
            row = next(item for item in cal if item["sample_id"] == sid)
            code, reason = K_CODE.get(sid, ("", "v2 人工复核剔除（非实物/营销图/错标子类）"))
            writer.writerow([code, sid, row["sub_type_primary"], sid in v1_ids, sid in v2_ids, sid in v3_ids, reason])

    met_rows = list(csv.DictReader((REPO / "data/met_open_access/manual_review_result_2026-12-25.csv").open(encoding="utf-8")))
    result_counts = Counter(r["review_result"] for r in met_rows)
    confirmed = sum(v for k, v in result_counts.items() if k.startswith("confirmed_"))
    rejected = sum(v for k, v in result_counts.items() if k.startswith("rejected_"))
    unique_oids = len({r["object_id"] for r in met_rows})
    dup_oids = {oid: count for oid, count in Counter(r["object_id"] for r in met_rows).items() if count > 1}
    summary = {
        "calibration": {
            "total": len(cal_ids),
            "kept_in_v2": len(kept_v2),
            "excluded_in_v2": len(excluded_v2),
            "excluded_codes": [K_CODE.get(sid, ("?", ""))[0] for sid in excluded_v2],
            "excluded_sample_ids": excluded_v2,
            "excluded_in_v3_codes": [K_CODE.get(sid, ("?", ""))[0] for sid in excluded_v3],
            "kept_in_v3": len(cal_ids) - len(excluded_v3),
            "post_exclusion_agreement_note": "留存 13 张中 C 盲评一致 11 张，11/13 = 84.6%（K07 判 su_xiu、K18 判 reject_other 为 2 张不一致）",
            "v1_rule_review_note": "v1 agreement_report.json 的 20/20 仅为规则关键词/元数据复核口径，不是双人人工一致率",
            "rows_equation": "20 - 7 = 13",
        },
        "met_manual_review": {
            "rows": len(met_rows),
            "unique_object_ids": unique_oids,
            "duplicate_object_id_rows": dup_oids,
            "confirmed": confirmed,
            "rejected": rejected,
            "by_result": dict(sorted(result_counts.items())),
            "equation": f"{confirmed} + {rejected} = {len(met_rows)}",
            "nature": "成员B 单人准入筛选记录（非双人交叉校验）；175 行中 2 个 object 因同时出现在 blue_and_white 与 famille_rose 候选池而各出现 2 次",
        },
    }
    (OUT / "met_review_counts.json").write_bytes((json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
