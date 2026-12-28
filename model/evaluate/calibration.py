"""置信度校准与人工确认阈值扫描（A-ML-07）。

用于在验证集上对分类置信度做温度缩放（Temperature Scaling），并按“拦截率 / 误拦率”
曲线选择人工确认阈值；仅依赖 numpy，可在离线环境复算。
"""

from __future__ import annotations

from typing import Any

import numpy as np


def softmax(logits: np.ndarray) -> np.ndarray:
    array = np.asarray(logits, dtype=np.float64)
    shifted = array - array.max(axis=1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=1, keepdims=True)


def apply_temperature(logits: np.ndarray, temperature: float) -> np.ndarray:
    if temperature <= 0:
        raise ValueError("temperature 必须大于 0")
    return softmax(np.asarray(logits, dtype=np.float64) / float(temperature))


def expected_calibration_error(
    probabilities: np.ndarray,
    labels: np.ndarray,
    *,
    predictions: np.ndarray | None = None,
    bins: int = 10,
) -> float:
    """多分类/二分类通用的期望校准误差 ECE（置信度分箱加权的 |准确率-平均置信度|）。"""

    probs = np.asarray(probabilities, dtype=np.float64)
    truth = np.asarray(labels, dtype=np.int64)
    if probs.ndim == 1:
        confidence = probs
        pred = (probs >= 0.5).astype(np.int64)
    else:
        pred = probs.argmax(axis=1) if predictions is None else np.asarray(predictions, dtype=np.int64)
        confidence = probs.max(axis=1)
    correct = (pred == truth).astype(np.float64)
    edges = np.linspace(0.0, 1.0, bins + 1)
    ece = 0.0
    total = len(confidence)
    for index in range(bins):
        lower, upper = edges[index], edges[index + 1]
        mask = (confidence > lower) & (confidence <= upper)
        if not mask.any():
            continue
        ece += (mask.sum() / total) * abs(correct[mask].mean() - confidence[mask].mean())
    return float(ece)


def fit_temperature(
    logits: np.ndarray,
    labels: np.ndarray,
    *,
    lower: float = 0.05,
    upper: float = 10.0,
    iterations: int = 60,
) -> tuple[float, float]:
    """在验证集上最小化负对数似然搜索最优温度；返回 (temperature, nll)。"""

    logits_array = np.asarray(logits, dtype=np.float64)
    truth = np.asarray(labels, dtype=np.int64)

    def nll(temp: float) -> float:
        probs = apply_temperature(logits_array, temp)
        picked = probs[np.arange(len(truth)), truth]
        return float(-np.log(np.clip(picked, 1e-12, 1.0)).mean())

    low, high = float(lower), float(upper)
    best_temp, best_nll = 1.0, nll(1.0)
    for _ in range(iterations):
        left = low + (high - low) / 3
        right = high - (high - low) / 3
        if nll(left) <= nll(right):
            high = right
        else:
            low = left
    candidate = (low + high) / 2
    candidate_nll = nll(candidate)
    if candidate_nll < best_nll:
        best_temp, best_nll = candidate, candidate_nll
    return round(best_temp, 4), round(best_nll, 6)


def sweep_threshold(
    confidences: np.ndarray,
    correct: np.ndarray,
    *,
    thresholds: list[float] | None = None,
) -> list[dict[str, Any]]:
    """扫描人工确认阈值：返回各阈值下需人工复核比例、错分拦截率与正确样本误拦率。"""

    scores = np.asarray(confidences, dtype=np.float64)
    hits = np.asarray(correct, dtype=bool)
    if len(scores) != len(hits):
        raise ValueError("confidences 与 correct 长度不一致")
    thresholds = thresholds or [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
    total_wrong = int((~hits).sum())
    total_right = int(hits.sum())
    rows: list[dict[str, Any]] = []
    for threshold in thresholds:
        ask = scores < threshold
        wrong_caught = int((ask & ~hits).sum())
        right_caught = int((ask & hits).sum())
        rows.append(
            {
                "threshold": float(threshold),
                "review_rate": round(float(ask.mean()), 4) if len(scores) else 0.0,
                "wrong_caught": wrong_caught,
                "wrong_total": total_wrong,
                "wrong_catch_rate": round(wrong_caught / total_wrong, 4) if total_wrong else 0.0,
                "right_flagged": right_caught,
                "right_total": total_right,
                "false_accept_low_confidence_rate": round(right_caught / total_right, 4) if total_right else 0.0,
            }
        )
    return rows


def calibrate_prediction_rows(
    validation_rows: list[dict[str, Any]],
    test_rows: list[dict[str, Any]],
    *,
    label_names: tuple[str, ...] | list[str],
) -> dict[str, Any]:
    """从逐样本预测导出行（含 ``prob_*`` 字段）拟合温度并输出校准前后指标。"""

    labels = list(label_names)

    def _matrix(rows: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        prob_rows: list[list[float]] = []
        truth: list[int] = []
        for row in rows:
            probs = []
            for name in labels:
                value = row.get(f"prob_{name}")
                if value is None:
                    raise ValueError(f"缺少 prob_{name} 字段")
                probs.append(float(value))
            prob_rows.append(probs)
            truth.append(labels.index(str(row["true_sub_type"])))
        probs_array = np.clip(np.asarray(prob_rows, dtype=np.float64), 1e-12, 1.0)
        probs_array = probs_array / probs_array.sum(axis=1, keepdims=True)
        return probs_array, np.asarray(truth, dtype=np.int64), np.zeros(len(rows), dtype=np.int64)

    val_probs, val_labels, _ = _matrix(validation_rows)
    test_probs, test_labels, _ = _matrix(test_rows)
    val_logits = np.log(val_probs)
    test_logits = np.log(test_probs)
    temperature, val_nll = fit_temperature(val_logits, val_labels)
    val_calibrated = apply_temperature(val_logits, temperature)
    test_calibrated = apply_temperature(test_logits, temperature)
    test_correct = test_calibrated.argmax(axis=1) == test_labels
    return {
        "method": "temperature_scaling_on_validation",
        "label_order": labels,
        "temperature": temperature,
        "validation_nll": val_nll,
        "validation_ece_before": round(expected_calibration_error(val_probs, val_labels), 4),
        "validation_ece_after": round(expected_calibration_error(val_calibrated, val_labels), 4),
        "test_accuracy": round(float(test_correct.mean()), 4) if len(test_correct) else 0.0,
        "test_ece_before": round(expected_calibration_error(test_probs, test_labels), 4),
        "test_ece_after": round(expected_calibration_error(test_calibrated, test_labels), 4),
        "threshold_sweep": sweep_threshold(
            test_calibrated.max(axis=1),
            test_correct,
            thresholds=[0.4, 0.5, 0.6, 0.7, 0.8, 0.9],
        ),
    }
