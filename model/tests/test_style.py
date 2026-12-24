"""风格特征与待训练占位测试（P2-16）：未训练投影层必须返回 STYLE_MODEL_NOT_READY，不写随机向量。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from model.scripts.make_smoke_dataset import _draw_synthetic
from model.style.extract import (
    STYLE_VECTOR_DIM,
    StyleModelNotReady,
    extract_style_vector,
    load_style_encoder,
    style_vector_is_valid,
)
from model.utils.weights import WeightIntegrityError, build_manifest, write_manifest


def _prepared_weights(tmp_path: Path, *, meta: dict | None = None) -> Path:
    weights = tmp_path / "style_weights"
    weights.mkdir(parents=True)
    (weights / "vit_style.pt").write_bytes(b"placeholder-not-a-real-checkpoint")
    if meta is not None:
        (weights / "style_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    write_manifest(weights, build_manifest(weights, model_version="style-v0"))
    return weights


def test_untrained_style_model_not_ready(tmp_path: Path) -> None:
    image = _draw_synthetic(("embroidery", "su_xiu"), 21, size=320)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(WeightIntegrityError):
        load_style_encoder(empty)

    untrained = _prepared_weights(
        tmp_path / "a", meta={"trained": False, "projection_trained": False}
    )
    with pytest.raises(StyleModelNotReady) as exc_info:
        load_style_encoder(untrained)
    assert exc_info.value.code == "STYLE_MODEL_NOT_READY"
    with pytest.raises(StyleModelNotReady):
        extract_style_vector(image, weights_dir=untrained)

    no_meta = _prepared_weights(tmp_path / "b", meta=None)
    with pytest.raises(StyleModelNotReady):
        load_style_encoder(no_meta)

    partial = _prepared_weights(
        tmp_path / "c", meta={"trained": True, "projection_trained": False}
    )
    with pytest.raises(StyleModelNotReady):
        load_style_encoder(partial)


def test_style_vector_validation_helper() -> None:
    assert STYLE_VECTOR_DIM == 512
    assert style_vector_is_valid([0.0] * 512) is True
    assert style_vector_is_valid([0.0] * 511) is False
    assert style_vector_is_valid(None) is False
    assert style_vector_is_valid([float("nan")] * 512) is False


def test_style_ready_meta_without_torch_is_reported(tmp_path: Path) -> None:
    # 声明已训练但环境无 torch 时应明确失败，而不是返回占位随机向量
    ready = _prepared_weights(
        tmp_path / "d",
        meta={"trained": True, "projection_trained": True, "model_name": "vit-style"},
    )
    with pytest.raises(StyleModelNotReady):
        load_style_encoder(
            ready
        )  # 占位权重不是合法 checkpoint 或缺 torch 时均应失败，不输出随机向量
