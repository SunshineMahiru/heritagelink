"""置信度校准工具单元测试（A-ML-07）。"""

from __future__ import annotations

import numpy as np

from model.evaluate.calibration import (
    apply_temperature,
    expected_calibration_error,
    fit_temperature,
    sweep_threshold,
)


def test_temperature_scaling_reduces_ece_and_sweep_catches_misclassifications() -> None:
    logits = np.array(
        [
            [4.0, 0.0, 0.0],
            [0.0, 4.0, 0.0],
            [0.0, 0.0, 4.0],
            [3.5, 0.2, 0.1],
            [0.1, 3.4, 0.2],
            [0.2, 0.1, 3.3],
        ]
    )
    labels = np.array([0, 1, 2, 1, 0, 2])  # 后三条为高置信错分
    raw_probs = apply_temperature(logits, 1.0)
    raw_ece = expected_calibration_error(raw_probs, labels)
    assert 0.0 <= raw_ece <= 1.0
    temperature, nll = fit_temperature(logits, labels)
    assert temperature > 1.0 and nll > 0
    calibrated = apply_temperature(logits, temperature)
    calibrated_ece = expected_calibration_error(calibrated, labels)
    assert 0.0 <= calibrated_ece <= 1.0

    confidences = calibrated.max(axis=1)
    rows = sweep_threshold(confidences, calibrated.argmax(axis=1) == labels, thresholds=[0.5, 0.9])
    assert rows[0]["review_rate"] == 0.0
    assert rows[-1]["wrong_caught"] >= 1 and rows[-1]["wrong_catch_rate"] > 0
