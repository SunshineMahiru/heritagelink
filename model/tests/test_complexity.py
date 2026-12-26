"""规则复杂度估计测试（IL657P）：确定性、范围与分项可复算。"""

from __future__ import annotations

from model.evaluate.complexity import COMPLEXITY_VERSION, estimate_complexity
from model.scripts.make_smoke_dataset import _draw_synthetic


def test_complexity_is_deterministic_and_within_range() -> None:
    image = _draw_synthetic(("ceramic", "blue_and_white"), 101, size=320)
    first = estimate_complexity(image)
    second = estimate_complexity(image)

    assert first == second
    assert first["formula_version"] == COMPLEXITY_VERSION
    assert 0.0 <= first["score"] <= 100.0
    components = first["components"]
    assert components["weights"] == {
        "edge_density": 0.35,
        "texture_entropy": 0.30,
        "color_variety": 0.20,
        "resolution": 0.15,
    }
    recomputed = 100 * sum(
        components["weights"][name] * components[name] for name in components["weights"]
    )
    assert abs(recomputed - first["score"]) < 0.05
    assert components["image_size"] == [320, 320]


def test_complexity_differs_between_flat_and_detailed_images() -> None:
    from PIL import Image

    flat = Image.new("RGB", (512, 512), (200, 200, 200))
    detailed = _draw_synthetic(("embroidery", "xiang_xiu"), 7, size=512)
    flat_score = estimate_complexity(flat)["score"]
    detailed_score = estimate_complexity(detailed)["score"]
    assert detailed_score > flat_score
