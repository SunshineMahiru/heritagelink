"""评估口径测试（IL657O）：级联联合概率与 Top-2 不再退化为主类命中率。"""

from __future__ import annotations

import numpy as np

from model.evaluate.evaluate import _top_k, cascade_subtype_probabilities
from model.taxonomy import SUB_TYPE_LABEL_NAMES


def test_cascade_probabilities_combine_craft_and_conditional_subtype() -> None:
    full = cascade_subtype_probabilities(
        np.asarray([0.7, 0.3]),
        {
            "ceramic": np.asarray([0.9, 0.1]),
            "embroidery": np.asarray([0.4, 0.6]),
        },
        {
            "ceramic": ["blue_and_white", "famille_rose"],
            "embroidery": ["su_xiu", "xiang_xiu"],
        },
    )
    assert abs(full.sum() - 1.0) < 1e-9
    positions = {name: index for index, name in enumerate(SUB_TYPE_LABEL_NAMES)}
    assert abs(full[positions["blue_and_white"]] - 0.63) < 1e-9
    assert abs(full[positions["famille_rose"]] - 0.07) < 1e-9
    assert abs(full[positions["su_xiu"]] - 0.12) < 1e-9
    assert abs(full[positions["xiang_xiu"]] - 0.18) < 1e-9
    # 真实 Top-2：青花(0.63) + 湘绣(0.18)，而不是把非陶瓷子类置 0 后的“大类命中”
    top2 = _top_k(full, 2)
    assert top2 == {positions["blue_and_white"], positions["xiang_xiu"]}


def test_top2_is_strictly_bounded_by_full_distribution() -> None:
    full = np.asarray([0.4, 0.3, 0.2, 0.1])
    assert _top_k(full, 1) == {0}
    assert _top_k(full, 2) == {0, 1}


def test_style_head_metrics_counts_multilabel_predictions_and_support() -> None:
    from model.evaluate.evaluate import style_head_metrics

    items = [
        {"craft_type": "ceramic", "style_tags": ["traditional_pattern"]},
        {
            "craft_type": "ceramic",
            "style_tags": ["traditional_pattern", "functional_ware"],
        },
    ]
    probabilities = np.array(
        [
            [0.9, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1],
            [0.8, 0.1, 0.1, 0.1, 0.4, 0.1, 0.1, 0.1, 0.1, 0.1],
        ]
    )
    metrics = style_head_metrics(items, probabilities)
    assert metrics["label_scope"] == "true_craft_tags_only"
    assert metrics["micro"]["tp"] == 2
    assert metrics["micro"]["fp"] == 0
    assert metrics["micro"]["fn"] == 1
    assert metrics["micro"]["precision"] == 1.0
    assert metrics["micro"]["recall"] == 0.6667
    assert metrics["exact_match"] == 0.5
    assert metrics["per_label"]["ceramic:traditional_pattern"]["support"] == 2
    assert metrics["per_label"]["ceramic:functional_ware"]["support"] == 1
    assert metrics["per_label"]["ceramic:functional_ware"]["predicted_positive"] == 0
    assert metrics["supported_label_count"] == 2
    assert metrics["zero_support_label_count"] == 8
    assert metrics["macro_f1_supported_labels"] == 0.5
