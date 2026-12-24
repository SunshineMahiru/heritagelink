"""分类与多标签评估指标（P2-17/P2-18/P2-20）：准确率、每类 P/R/F1、宏平均、混淆矩阵与错误分析。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any


def confusion_matrix(
    y_true: Sequence[str], y_pred: Sequence[str], labels: Sequence[str]
) -> list[list[int]]:
    if len(y_true) != len(y_pred):
        raise ValueError("真实标签与预测标签数量不一致")
    index = {label: position for position, label in enumerate(labels)}
    matrix = [[0 for _ in labels] for _ in labels]
    for truth, predicted in zip(y_true, y_pred, strict=False):
        if truth not in index or predicted not in index:
            raise ValueError(f"标签不在评估集合内：true={truth} pred={predicted}")
        matrix[index[truth]][index[predicted]] += 1
    return matrix


def classification_report(
    y_true: Sequence[str], y_pred: Sequence[str], labels: Sequence[str]
) -> dict[str, Any]:
    """返回 accuracy、macro_f1、每类指标与混淆矩阵（不支持标签按 0 计）。"""

    if not y_true:
        raise ValueError("评估样本不能为空")
    matrix = confusion_matrix(y_true, y_pred, labels)
    total = len(y_true)
    per_label: dict[str, dict[str, float | int]] = {}
    for row, label in enumerate(labels):
        true_positive = matrix[row][row]
        support = sum(matrix[row])
        predicted_total = sum(matrix[col][row] for col in range(len(labels)))
        precision = true_positive / predicted_total if predicted_total else 0.0
        recall = true_positive / support if support else 0.0
        f1 = (
            2 * precision * recall / (precision + recall) if precision + recall else 0.0
        )
        per_label[str(label)] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
        }
    correct = sum(
        1
        for truth, predicted in zip(y_true, y_pred, strict=False)
        if truth == predicted
    )
    macro_f1 = sum(float(per_label[str(label)]["f1"]) for label in labels) / len(labels)
    return {
        "accuracy": round(correct / total, 4),
        "macro_f1": round(macro_f1, 4),
        "sample_count": total,
        "labels": [str(label) for label in labels],
        "per_label": per_label,
        "confusion_matrix": matrix,
    }


def top_k_accuracy(
    probabilities: Sequence[Sequence[float]], y_true_index: Sequence[int], k: int
) -> float:
    if not probabilities or len(probabilities) != len(y_true_index):
        raise ValueError("概率与标签数量不一致")
    if k < 1:
        raise ValueError("k 必须大于等于 1")
    hits = 0
    for row, truth in zip(probabilities, y_true_index, strict=False):
        ranked = sorted(range(len(row)), key=lambda idx: float(row[idx]), reverse=True)[
            :k
        ]
        if truth in ranked:
            hits += 1
    return round(hits / len(probabilities), 4)


def error_analysis(
    samples: Sequence[dict[str, Any]],
    y_true: Sequence[str],
    y_pred: Sequence[str],
    *,
    max_examples: int = 20,
) -> dict[str, Any]:
    """统计分错样本的类别分布、主要混淆对与代表样本（P2-20）。"""

    if len(samples) != len(y_true) or len(y_true) != len(y_pred):
        raise ValueError("样本与标签数量不一致")
    confusions: Counter[tuple[str, str]] = Counter()
    misclassified: list[dict[str, Any]] = []
    for sample, truth, predicted in zip(samples, y_true, y_pred, strict=False):
        if truth == predicted:
            continue
        confusions[(truth, predicted)] += 1
        misclassified.append(
            {
                "sample_id": sample.get("sample_id"),
                "true": truth,
                "predicted": predicted,
                "image": sample.get("image") or sample.get("path"),
            }
        )
    top_pairs = [
        {"true": pair[0], "predicted": pair[1], "count": count}
        for pair, count in confusions.most_common(max_examples)
    ]
    return {
        "misclassified_count": len(misclassified),
        "misclassified_rate": (
            round(len(misclassified) / len(y_true), 4) if y_true else 0.0
        ),
        "top_confusions": top_pairs,
        "examples": misclassified[:max_examples],
    }


def macro_f1_from_report(report: dict[str, Any]) -> float:
    return float(report["macro_f1"])
