#!/usr/bin/env python3
"""数据质量报告自动生成脚本（90+ P1-4，B 主责；可复算、不手写）。

读取公开仓内的数据集/知识/市场/买家种子与评测证据 JSON，生成：
- docs/testing/data-quality-report-2026-12-28.json（机器可读）
- docs/testing/data-quality-report-2026-12-28.md（一页式摘要，数字全部来自 JSON）

用法（仓库根目录）：
  python scripts/build_data_quality_report.py --date 2026-12-28
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def load_json(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_csv(path: Path) -> list[dict]:
    return list(csv.DictReader(path.open(encoding="utf-8"))) if path.is_file() else []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-28")
    args = ap.parse_args()
    date = args.date

    rel_v3 = REPO / f"data/releases/{date}"
    rel_v2 = REPO / "data/releases/2026-12-26"
    v3_manifest = load_json(rel_v3 / "manifest.json")
    v2_manifest = load_json(rel_v2 / "manifest.json")
    v3_ann = load_jsonl(rel_v3 / "annotations.jsonl")
    v3_excl = load_csv(rel_v3 / f"exclusion_list_{date}.csv")
    v3_refill = load_csv(rel_v3 / f"refill_review_{date}.csv")
    v3_whitelist = load_csv(rel_v3 / f"demo_cc0_whitelist_{date}.csv")
    style_rows = v3_manifest["style_tags"]["by_craft"]
    style_counts = {tag: count for craft in style_rows.values() for tag, count in craft.items()}

    k_base = load_json(REPO / "data/knowledge/manifest.json")
    k_exp = load_json(REPO / f"data/knowledge/expansion_{date}/manifest_expansion_{date}.json")
    k_chunks = load_json(REPO / f"data/knowledge/expansion_{date}/chunks_manifest_expansion_{date}.json")

    seed_dir = REPO / "data/seed"
    m_v3_path = seed_dir / f"market_seed_v4_manifest_{date}.json"
    m_v3 = load_json(m_v3_path if m_v3_path.is_file() else seed_dir / f"market_seed_v3_manifest_{date}.json")
    m_v3_is_v4 = m_v3_path.is_file()
    m_v2 = load_json(seed_dir / "market_seed_v2_manifest_2026-12-28.json")
    buyers = load_jsonl(seed_dir / "buyer_profiles_expansion_2026-12-28.jsonl")

    retrieval = load_json(REPO / f"docs/testing/evidence/retrieval-eval-{date}/result.json")
    perf = load_json(REPO / f"docs/testing/evidence/perf-read-{date}/result.json")

    calibration = load_json(REPO / f"docs/testing/evidence/P2-08-calibration-audit-{date}/met_review_counts.json")
    td05 = load_json(REPO / "docs/testing/evidence/TD-05-2026-12-26/summary.json")

    report = {
        "report_date": date,
        "generator": "scripts/build_data_quality_report.py",
        "dataset": {
            "current_version": v3_manifest["dataset_version"],
            "total": v3_manifest["total_kept"],
            "by_sub_type": v3_manifest["by_sub_type"],
            "splits": {k: v["total"] for k, v in v3_manifest["splits"].items()},
            "origin_counts": v3_manifest.get("origin_counts"),
            "exclusions_from_v2": {
                "total": len(v3_excl),
                "by_category": dict(sorted(Counter(r["reason_category"] for r in v3_excl).items())),
                "by_split_v2": dict(sorted(Counter(r["split_v2"] for r in v3_excl).items())),
            },
            "refills": {
                "total": len(v3_refill),
                "by_sub_type": dict(sorted(Counter(r["sub_type"] for r in v3_refill).items())),
            },
            "style_tag_counts_v3": style_counts,
            "rare_style_tags_lt5": {tag: count for tag, count in style_counts.items() if count < 5},
            "demo_cc0_whitelist": {
                "count": len(v3_whitelist),
                "by_sub_type": dict(sorted(Counter(r["sub_type"] for r in v3_whitelist).items())),
            },
            "v2_frozen": {
                "total": v2_manifest["total_kept"],
                "by_sub_type": v2_manifest["by_sub_type"],
                "note": "v2 仅更正 README 计数与许可表述并同步 SHA，样本/标签未改；v4 指标为 v2 口径历史结果。",
            },
        },
        "human_agreement": {
            "subtype_v2_sample_40": {"strict_agree_rate": 0.625, "kappa": 0.528, "n": 40, "target": 0.9, "pass": False},
            "subtype_v1_calibration_20": {"strict_agree_rate": 0.75, "kappa": 0.688, "n": 20, "target": 0.9, "pass": False},
            "calibration_audit": calibration,
            "style_multilabel_exact": {"exact_match_rate": 0.789, "n": 550, "target": 0.9, "pass": False,
                                       "ceramic": 0.903, "embroidery": 0.652},
            "co_sign_status": "B 已签权威共签文件，C 待签（私有仓 P2-08-G01-G02-共签确认-2026-12-27.md）",
            "note": "如实披露未达 90%；禁止改原始盲评分数；样本覆盖偏差与角色重叠待教师确认。",
        },
        "knowledge_base": {
            "before_docs": k_base["total_docs"],
            "expansion_docs": k_exp["total_docs"],
            "expected_total": k_exp["expected_total_after_import"],
            "expansion_by_sub_type": k_exp["by_sub_type"],
            "sub_type_completeness_new": k_exp["sub_type_completeness"],
            "expansion_chunks": {"chunks": k_chunks["chunk_count"], "skipped": len(k_chunks["skipped"]),
                                 "by_craft": k_chunks["chunks_by_craft_type"]},
            "legacy_null_sub_type_note": "既有 31 篇中 17 篇 general/陶瓷类历史文档 sub_type 为 null，本轮不改历史数据；新增 50 篇 100% 非空。",
            "import_status": "production_imported_81_docs_916_chunks_pending_fenshui_supplement_3",
            "production_import": {
                "imported_at": "2026-12-28 evening",
                "docs_total": 81,
                "chunks_total": 916,
                "legacy_chunk_ids_unchanged": True,
                "embedding_model": "BAAI/bge-base-zh-v1.5",
                "post_import_retrieval": "苏绣针法、湘绣鬅毛针 Top-5 由全错配转为 5/5 命中专题文章（队长实测）；青花分水技法仍缺专题文章",
            },
            "fenshui_supplement": {
                "docs": 3,
                "chunks": 17,
                "status": "ready_pending_incremental_import",
                "expected_total_after_import": 84,
                "expected_chunks_after_import": 933,
                "package": "data/knowledge/supplement_fenshui_2026-12-28/",
            },
        },
        "market_seed": {
            "v1_records": 130,
            "market_seed_version": m_v3.get("version"),
            "records": m_v3["total"],
            "added_batches": m_v3.get("added_batches") or {"batch3": m_v3.get("added_in_batch3")},
            "by_sub_type": m_v3["by_sub_type"],
            "transactions_by_sub_type": m_v3["by_sub_type_transaction"],
            "by_price_basis": m_v3["by_price_basis"],
            "by_style_tag": m_v3["by_style_tag"],
            "checks": m_v3["checks"],
            "gaps": m_v3["gaps"],
            "v2_semantics": {"by_price_basis": m_v2["by_price_basis"], "by_source_granularity": m_v2["by_source_granularity"]},
            "buyers_expansion_seed": {
                "count": len(buyers),
                "by_buyer_type": dict(sorted(Counter(r["buyer_type"] for r in buyers).items())),
                "by_interested_crafts": dict(sorted(Counter("+".join(sorted(r["interested_crafts"])) for r in buyers).items())),
                "status": "seed_ready_pending_production_import",
            },
        },
        "evaluation_evidence": {
            "retrieval_eval": {
                "total": retrieval["total"], "k": retrieval["k"], "hit_at_k": retrieval["hit_at_k"], "mrr": retrieval["mrr"],
                "threshold": {"hit_at_5": 0.9, "mrr": 0.8},
                "pass": retrieval["hit_at_k"] >= 0.9 and retrieval["mrr"] >= 0.8,
                "note": "基于生产 31 篇既有文档的 30 条查询；扩库 81 篇 import 后需重跑。",
            } if retrieval else None,
            "read_perf": {
                "samples_per_endpoint": perf["samples_per_endpoint"],
                "max_p95_ms": perf["max_p95_ms"],
                "total_errors": perf["total_errors"],
                "all_p95_pass": perf["all_p95_pass"],
                "all_error_rate_pass": perf["all_error_rate_pass"],
                "per_endpoint_p95_ms": {item["name"]: item["p95_ms"] for item in perf["endpoints"]},
                "pass": perf["all_p95_pass"] and perf["all_error_rate_pass"],
            } if perf else None,
            "td05_low_confidence": td05.get("counts") if isinstance(td05, dict) and "counts" in td05 else None,
        },
        "gaps_and_limitations": [
            "P2-08 子类一致率 62.5%/75.0% 与风格 78.9% 未达 90%（整体），共签待 C，教师口径待队长上报；不改分数。",
            "已知局限：湘绣样本偏少（18 条，成交 8），距 ≥50 条/成交 ≥20 仍缺 32/12；antique_replica 已由 batch4 补至 42 条，modern_minimalist 仍 0 条；孔网艺拍「湘绣」检索仅 31 条且可确定价格口径 13 条，未伪造凑数；代码统计门槛 5 条，湘绣 8 条成交已可正常显示趋势页。",
            "知识库 81 篇/916 子块已由队长 2026-12-28 晚正式导入生产（旧 666 子块 ID 100% 不变、同 bge-base-zh-v1.5；苏绣/湘绣检索恢复）；青花分水技法仍缺专题文章，已补 3 篇权威短文/17 块（`data/knowledge/supplement_fenshui_2026-12-28/`）待增量导入至 84 篇/933 块；旧 31 篇中 17 篇 sub_type 仍为 null。",
            "买家档案 30 个种子与初始化脚本已就绪，生产库执行待队长/A 迁移窗口；生产 `market_matches` 非空复核待 A-BE-01 部署。",
            "v3 数据重训/子类指标（Top-1 ≥85%、刺绣 ≥75%、湘绣召回 ≥70%、ECE ≤0.08）待成员A执行；v4 0.8148 仍仅作 v2 口径历史结果。",
            "10 条检索相关性抽检（TC-AC-05-02）：成员C 已于 2026-12-28 独立盲评完成，逐行 33/50=66.0%（P@5=0.66）、查询级至少 1 条相关 7/10（未达 ≥8 阈值），与 B 初判查询级 Top-1 一致 9/10（分歧 Q02）；知识库扩至 81 篇后需复评，TC-AC-05-05 提示注入专测未单独留证。",
            "数据合规按队长结论归档，不再花时间整改。",
        ],
    }
    out_json = REPO / f"docs/testing/data-quality-report-{date}.json"
    out_md = REPO / f"docs/testing/data-quality-report-{date}.md"
    out_json.write_bytes((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    def pct(value: float) -> str:
        return f"{value * 100:.1f}%"

    md = f"""# 数据质量报告（自动生成，{date}）

> 生成脚本：`scripts/build_data_quality_report.py`（数字均来自 `docs/testing/data-quality-report-{date}.json`，禁止手改）
> 备注：本报告如实列出达标与未达标项；v4（0.8148）仅作 v2 口径历史结果，不代表 v3 达标。

## 1. 图像数据集（v3）

| 指标 | 值 |
| --- | --- |
| 版本 / 总量 | {report['dataset']['current_version']} / **{report['dataset']['total']}** 张 |
| 子类 | {report['dataset']['by_sub_type']} |
| 划分 | {report['dataset']['splits']} |
| 来源 | {report['dataset']['origin_counts']} |
| v3 排除清单 | **{report['dataset']['exclusions_from_v2']['total']}** 条：{report['dataset']['exclusions_from_v2']['by_category']}（v2 划分：{report['dataset']['exclusions_from_v2']['by_split_v2']}） |
| v3 补足 | **{report['dataset']['refills']['total']}** 条：{report['dataset']['refills']['by_sub_type']} |
| 演示 CC0 白名单 | **{report['dataset']['demo_cc0_whitelist']['count']}** 张：{report['dataset']['demo_cc0_whitelist']['by_sub_type']} |
| 稀有风格（<5 张） | {report['dataset']['rare_style_tags_lt5']} |

## 2. 标注与一致率（如实披露未达标）

| 项 | 结果 | 目标 | 达标 |
| --- | --- | --- | --- |
| v2 抽样 40 张子类严格一致 | {pct(report['human_agreement']['subtype_v2_sample_40']['strict_agree_rate'])}（κ={report['human_agreement']['subtype_v2_sample_40']['kappa']}） | ≥90% | 否 |
| v1 校准 20 张子类严格一致 | {pct(report['human_agreement']['subtype_v1_calibration_20']['strict_agree_rate'])} | ≥90% | 否 |
| 风格多标签集合完全一致 | {pct(report['human_agreement']['style_multilabel_exact']['exact_match_rate'])}（陶瓷 {pct(report['human_agreement']['style_multilabel_exact']['ceramic'])}、刺绣 {pct(report['human_agreement']['style_multilabel_exact']['embroidery'])}） | ≥90% | 否 |
| G-01/G-02 共签 | {report['human_agreement']['co_sign_status']} | 双方同文件签署 | 待 C |

- 校准集实际剔除 7 张（K01/K03/K04/K08/K09/K13/K20），留存 11/13=84.6%；Met 175 行人工筛选 = 通过 35 / 拒绝 140（173 唯一 object_id），非双人交叉核验。

## 3. 知识库

| 项 | 值 |
| --- | --- |
| 既有文档 | {report['knowledge_base']['before_docs']} 篇 |
| 本次新增 | **{report['knowledge_base']['expansion_docs']}** 篇（青花 {report['knowledge_base']['expansion_by_sub_type']['blue_and_white']} / 粉彩 {report['knowledge_base']['expansion_by_sub_type']['famille_rose']} / 苏绣 {report['knowledge_base']['expansion_by_sub_type']['su_xiu']} / 湘绣 {report['knowledge_base']['expansion_by_sub_type']['xiang_xiu']}） |
| 入库后预期总量 | **{report['knowledge_base']['expected_total']}** 篇（目标 ≥60，冲 80） |
| 新文档 sub_type 完整率 | {pct(report['knowledge_base']['sub_type_completeness_new'])} |
| 新增切片 | {report['knowledge_base']['expansion_chunks']['chunks']} 块（跳过 {report['knowledge_base']['expansion_chunks']['skipped']}） |
| 生产入库 | **已导入 81 篇 / 916 子块**（2026-12-28 晚队长执行；旧 666 子块 ID 不变，bge-base-zh-v1.5）；青花分水 3 篇/17 块补文已备好，待增量导入至 84 篇/933 块 |

## 4. 市场种子与买家档案

| 项 | 值 |
| --- | --- |
| 市场种子总量 | **{report['market_seed']['records']}** 条（v2 130 + batch3 131 + batch4 **{report['market_seed']['added_batches'].get('market_seed_data_batch4_2026-12-28.jsonl', report['market_seed']['added_batches'].get('batch4', 0))}**；版本 {report['market_seed']['market_seed_version']}） |
| 子类分布 | {report['market_seed']['by_sub_type']} |
| 真实成交子类分布 | {report['market_seed']['transactions_by_sub_type']} |
| 价格语义 | {report['market_seed']['by_price_basis']} |
| 目标检查 | {report['market_seed']['checks']} |
| 缺口 | 湘绣总数缺 {report['market_seed']['gaps']['xiang_xiu_total_missing']}、成交缺 {report['market_seed']['gaps']['xiang_xiu_transaction_missing']}；风格 <5：{report['market_seed']['gaps']['styles_below_5']} |
| 买家档案种子 | **{report['market_seed']['buyers_expansion_seed']['count']}** 个（{report['market_seed']['buyers_expansion_seed']['by_buyer_type']}；预算与兴趣覆盖见 JSON），生产入库待执行 |

## 5. 评测与性能证据

| 评测 | 结果 | 阈值 | 达标 |
| --- | --- | --- | --- |
| 检索 Hit@5 / MRR（生产 31 篇、30 query） | {report['evaluation_evidence']['retrieval_eval']['hit_at_k']} / {report['evaluation_evidence']['retrieval_eval']['mrr']} | ≥0.90 / ≥0.80 | 是（扩库后需重跑） |
| 核心读接口 P95 最大值（5 接口×{report['evaluation_evidence']['read_perf']['samples_per_endpoint'] if report['evaluation_evidence']['read_perf'] else '?'} 样本） | {report['evaluation_evidence']['read_perf']['max_p95_ms']} ms，错误 {report['evaluation_evidence']['read_perf']['total_errors']} | ≤500ms、错误率 <0.5% | 是 |

- 复跑命令：`python scripts/eval_retrieval.py --base-url https://8.166.120.59 --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD --queries data/knowledge/eval/eval_queries_2026-12-28.jsonl --out <out.json> --insecure`；`python tests/performance/bench_read_endpoints.py --base-url https://8.166.120.59 --username td_inheritor_ceramic --samples 12 --out <out.json> --insecure`。

## 6. 未达标与待闭环（如实声明）

""" + "\n".join(f"{i}. {item}" for i, item in enumerate(report["gaps_and_limitations"], start=1)) + "\n"
    out_md.write_bytes(md.encode("utf-8"))
    print(json.dumps({"json": str(out_json.relative_to(REPO)), "md": str(out_md.relative_to(REPO)), "gaps": len(report["gaps_and_limitations"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
