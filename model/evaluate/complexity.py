"""规则复杂度估计（P2-22 / 分析报告复杂度字段）：确定性、可从图片复算的 0~100 分。

复杂度只表示规则估计的制作复杂度，不代表艺术价值、质量、真伪或年代；输出分项与权重，
便于报告与验收复核（EV-04）。公式版本 ``complexity-v1``。

分项定义（均在 224×224 RGB 上计算，输入尺寸取原图较小边）：
- edge_density：灰度 Sobel 梯度幅值 > 0.12 的像素占比；
- texture_entropy：灰度直方图香农熵 / 8（归一化到 0~1）；
- color_variety：RGB 三通道标准差的均值 / 64（截断到 0~1）；
- resolution：min(1, min(width, height) / 1000)。

总分 = 100 × (0.35·edge_density + 0.30·texture_entropy + 0.20·color_variety + 0.15·resolution)。
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image

from model.taxonomy import IMAGE_SIZE

COMPLEXITY_VERSION = "complexity-v1"
_WEIGHTS = {
    "edge_density": 0.35,
    "texture_entropy": 0.30,
    "color_variety": 0.20,
    "resolution": 0.15,
}


def _sobel_magnitude(gray: np.ndarray) -> np.ndarray:
    padded = np.pad(gray, 1, mode="edge")
    gx = (
        -padded[:-2, :-2]
        + padded[:-2, 2:]
        - 2 * padded[1:-1, :-2]
        + 2 * padded[1:-1, 2:]
        - padded[2:, :-2]
        + padded[2:, 2:]
    ) / 8.0
    gy = (
        -padded[:-2, :-2]
        - 2 * padded[:-2, 1:-1]
        - padded[:-2, 2:]
        + padded[2:, :-2]
        + 2 * padded[2:, 1:-1]
        + padded[2:, 2:]
    ) / 8.0
    return np.sqrt(gx * gx + gy * gy)


def estimate_complexity(image: Image.Image) -> dict[str, object]:
    """按 ``complexity-v1`` 计算确定性的复杂度评分与分项。"""

    rgb = image.convert("RGB")
    width, height = rgb.size
    resized = rgb.resize((IMAGE_SIZE, IMAGE_SIZE), Image.Resampling.BILINEAR)
    array = np.asarray(resized, dtype=np.float32) / 255.0
    gray = (
        0.299 * array[:, :, 0] + 0.587 * array[:, :, 1] + 0.114 * array[:, :, 2]
    )
    edge_density = float((_sobel_magnitude(gray) > 0.12).mean())

    histogram, _ = np.histogram(gray, bins=256, range=(0.0, 1.0))
    probabilities = histogram[histogram > 0] / float(gray.size)
    entropy = float(-(probabilities * np.log2(probabilities)).sum())
    texture_entropy = min(1.0, max(0.0, entropy / 8.0))

    color_variety = min(1.0, float(array.std(axis=(0, 1)).mean()) / 64.0)
    resolution = min(1.0, min(width, height) / 1000.0)

    components: dict[str, float] = {
        "edge_density": round(edge_density, 4),
        "texture_entropy": round(texture_entropy, 4),
        "color_variety": round(color_variety, 4),
        "resolution": round(resolution, 4),
    }
    score = 100.0 * sum(_WEIGHTS[name] * components[name] for name in _WEIGHTS)
    return {
        "score": round(min(100.0, max(0.0, score)), 2),
        "formula_version": COMPLEXITY_VERSION,
        "components": {
            **components,
            "weights": dict(_WEIGHTS),
            "image_size": [int(width), int(height)],
            "note": "规则估计的制作复杂度，不代表艺术价值、质量、真伪或年代",
        },
    }


def is_finite_score(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )
