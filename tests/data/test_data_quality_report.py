"""数据质量报告与评测证据一致性测试（90+ P1-4 / P0-2 / P0-6）。"""

from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DATE = "2026-12-28"


def _load(rel: str) -> dict:
    return json.loads((REPO / rel).read_text(encoding="utf-8"))


def test_quality_report_matches_source_manifests() -> None:
    report = _load(f"docs/testing/data-quality-report-{DATE}.json")
    ds = report["dataset"]
    assert ds["total"] == 550
    assert ds["exclusions_from_v2"]["total"] == 40
    assert ds["refills"]["total"] == 40
    assert ds["demo_cc0_whitelist"]["count"] == 121
    assert report["knowledge_base"]["expected_total"] == 81
    assert report["knowledge_base"]["expansion_docs"] == 50
    assert report["knowledge_base"]["sub_type_completeness_new"] == 1.0
    ms = report["market_seed"]
    assert ms["records"] == 316
    assert ms["market_seed_version"] == "market-seed-v4-2026-12-28"
    assert ms["by_sub_type"]["blue_and_white"] == 82
    assert ms["by_sub_type"]["xiang_xiu"] == 18
    assert ms["transactions_by_sub_type"]["xiang_xiu"] == 8
    assert ms["checks"]["total_ge_240"] is True
    assert ms["checks"]["xiang_xiu_ge_50"] is False
    assert ms["buyers_expansion_seed"]["count"] == 30
    assert report["human_agreement"]["subtype_v2_sample_40"]["strict_agree_rate"] == 0.625
    assert report["human_agreement"]["style_multilabel_exact"]["exact_match_rate"] == 0.789


def test_eval_evidence_artifacts() -> None:
    retrieval = _load(f"docs/testing/evidence/retrieval-eval-{DATE}/result.json")
    assert retrieval["total"] == 30 and retrieval["k"] == 5
    assert retrieval["hit_at_k"] >= 0.90 and retrieval["mrr"] >= 0.80
    perf = _load(f"docs/testing/evidence/perf-read-{DATE}/result.json")
    assert perf["all_p95_pass"] is True and perf["all_error_rate_pass"] is True
    assert perf["max_p95_ms"] <= 500 and perf["total_errors"] == 0
    issues = _load(f"docs/testing/evidence/gitee-issues-{DATE}.json")
    assert issues["total"] >= 13 and issues["by_state"].get("closed", 0) + len(issues["open_issues"]) == issues["total"]
    rel = REPO / f"docs/testing/evidence/retrieval-eval-{DATE}/relevance_top5_10.csv"
    lines = rel.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 51  # header + 10 queries * top5


def test_quality_report_generator_is_reproducible_contract() -> None:
    script = (REPO / "scripts/build_data_quality_report.py").read_text(encoding="utf-8")
    assert "data-quality-report-" in script and "gaps_and_limitations" in script
    md = (REPO / f"docs/testing/data-quality-report-{DATE}.md").read_text(encoding="utf-8")
    assert "自动生成" in md and "未达标" in md
    assert "modern_minimalist" in md and "湘绣" in md
