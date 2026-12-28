"""HeritageBench 汇总脚本测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "run_heritagebench.py"
_SPEC = importlib.util.spec_from_file_location("run_heritagebench", _MODULE_PATH)
assert _SPEC and _SPEC.loader
run_heritagebench = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(run_heritagebench)


def test_run_benchmark_marks_targets_honestly() -> None:
    retrieval = {"total": 30, "k": 5, "hit_at_k": 1.0, "mrr": 0.9833}
    agent = {"total": 24, "success_rate": 0.9167, "tool_accuracy": 0.9167, "avg_tool_tokens": 0.0}
    labels = ["blue_and_white", "famille_rose", "su_xiu", "xiang_xiu"]
    matrix = [
        [10, 1, 0, 0],
        [0, 21, 1, 0],
        [0, 0, 12, 6],
        [0, 0, 7, 12],
    ]
    evaluation = {
        "model_version": "efficientnet_b0_se-v5",
        "sample_count": 59,
        "craft_accuracy": 0.963,
        "metrics": {
            "accuracy": 0.7901,
            "macro_f1": 0.7746,
            "top_k": {"k2": 0.9753},
            "labels": labels,
            "confusion_matrix": matrix,
            "per_label": {
                "xiang_xiu": {"precision": 0.5294, "recall": 0.6, "f1": 0.5625, "support": 15},
                "su_xiu": {"precision": 0.6667, "recall": 0.6364, "f1": 0.6512, "support": 11},
            },
        },
    }
    calibration = {
        "temperature": 1.461,
        "validation_ece_before": 0.0684,
        "validation_ece_after": 0.0325,
        "test_ece_before": 0.1162,
        "test_ece_after": 0.0613,
        "test_accuracy": 0.7901,
    }
    summary = run_heritagebench.run_benchmark(
        retrieval=retrieval,
        agent=agent,
        model_evaluation=evaluation,
        calibration=calibration,
    )
    checks = {item["metric"]: item for item in summary["checks"]}
    assert checks["retrieval.hit_at_k"]["passed"] is True
    assert checks["agent.success_rate"]["passed"] is True
    assert checks["model.top1_accuracy"]["passed"] is False  # 0.7901 < 0.85 如实判未达标
    assert checks["model.xiang_xiu_recall"]["passed"] is False
    assert checks["calibration.test_ece_after"]["passed"] is True
    model_summary = summary["components"]["model"]
    assert model_summary["embroidery_subset_total"] == 37
    assert model_summary["embroidery_subset_top1"] == round(24 / 37, 4)
    markdown = run_heritagebench.render_markdown(summary, summary["checks"])
    assert "FAIL" in markdown and "PASS" in markdown
