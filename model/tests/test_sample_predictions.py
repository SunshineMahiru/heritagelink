"""逐样本预测导出测试（TD-05）：API 条件置信度与评估联合概率口径分离且可复算。"""

from __future__ import annotations

import numpy as np

from model.evaluate.sample_predictions import build_sample_row, summarize_predictions
from model.taxonomy import CRAFT_SUB_TYPES


def _row(**overrides):
    params = {
        "split": "test",
        "item": {
            "sample_id": "s-1",
            "image": "data/raw/x.jpg",
            "craft_type": "ceramic",
            "sub_type": "blue_and_white",
        },
        "craft_probs": np.asarray([0.9, 0.1]),
        "conditional_probs_by_craft": {
            "ceramic": np.asarray([0.7, 0.3]),
            "embroidery": np.asarray([0.6, 0.4]),
        },
        "craft_labels": ["ceramic", "embroidery"],
        "subtype_by_craft": {k: list(v) for k, v in CRAFT_SUB_TYPES.items()},
    }
    params.update(overrides)
    return build_sample_row(**params)


def test_build_sample_row_exposes_api_and_joint_confidence() -> None:
    row = _row()
    assert row["true_sub_type"] == "blue_and_white"
    assert row["predicted"] == "blue_and_white"
    assert row["confidence"] == 0.7  # API sub_confidence: 条件 softmax 最大值
    assert row["craft_pred"] == "ceramic"
    assert row["craft_confidence"] == 0.9
    assert row["correct"] is True
    # 完整 4 类联合概率：ceramic 0.9×[0.7,0.3]=[0.63,0.27]，embroidery 0.1×[0.6,0.4]=[0.06,0.04]
    assert row["joint_predicted"] == "blue_and_white"
    assert row["joint_confidence"] == 0.63
    assert row["joint_correct"] is True
    assert row["top2_predicted"] == "famille_rose"
    assert row["top2_joint_confidence"] == 0.27
    assert row["prob_blue_and_white"] == 0.63
    assert row["prob_famille_rose"] == 0.27
    assert row["prob_su_xiu"] == 0.06
    assert row["prob_xiang_xiu"] == 0.04
    assert round(sum(row[k] for k in row if k.startswith("prob_")), 6) == 1.0


def test_summary_bins_use_primary_and_joint_confidence_separately() -> None:
    rows = [
        _row(),
        _row(
            item={
                "sample_id": "s-2",
                "image": "x2.jpg",
                "craft_type": "ceramic",
                "sub_type": "famille_rose",
            }
        ),
    ]
    summary = summarize_predictions(rows, "test")
    assert summary["sample_count"] == 2
    assert summary["api_conditional"]["accuracy"] == 0.5
    assert summary["api_conditional"]["confidence_bins"]["0.6_to_0.8"]["count"] == 2
    assert summary["eval_joint"]["confidence_bins"]["0.6_to_0.8"]["count"] == 2
    assert summary["errors"][0]["sample_id"] == "s-2"
    assert summary["errors"][0]["predicted"] == "blue_and_white"
