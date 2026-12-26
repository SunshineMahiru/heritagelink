"""风格特征与待训练占位测试（P2-16）：未训练投影层必须返回 STYLE_MODEL_NOT_READY，不写随机向量。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from model.scripts.make_smoke_dataset import _draw_synthetic
from model.style.extract import (
    STYLE_EMBEDDING_DIM,
    STYLE_VECTOR_DIM,
    StyleModelNotReady,
    build_vit_style_encoder,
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


def test_style_projection_training_and_umap_visualization(
    smoke_dataset: Path,
    smoke_manifest: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("torch")
    from model.scripts.visualize_style_umap import project_style_umap
    from model.style.train import train_style_projection
    from model.utils.weights import require_weights

    output = tmp_path / "style_train"
    summary = train_style_projection(
        dataset_root=smoke_dataset,
        manifest_dir=smoke_manifest,
        output_dir=output,
        epochs=1,
        batch_size=4,
        seed=20261224,
        max_train_samples=4,
        device="cpu",
    )
    weights_dir = Path(summary["weights_dir"])
    meta = json.loads((weights_dir / "style_meta.json").read_text(encoding="utf-8"))
    assert meta["trained"] is True and meta["projection_trained"] is True
    manifest = require_weights(weights_dir)
    assert manifest["model_type"] == "vit_style_projection"
    _, loaded_meta = load_style_encoder(weights_dir)
    assert loaded_meta["projection_trained"] is True
    image = _draw_synthetic(("ceramic", "blue_and_white"), 31, size=320)
    extracted = extract_style_vector(image, weights_dir=weights_dir)
    assert style_vector_is_valid(extracted["style_vector"]) is True

    monkeypatch.setitem(__import__("sys").modules, "umap", None)
    with pytest.raises(RuntimeError) as exc_info:
        project_style_umap(
            dataset_root=smoke_dataset,
            manifest_dir=smoke_manifest,
            weights_dir=weights_dir,
            output_dir=tmp_path / "umap_missing",
            split="validation",
            max_samples=4,
        )
    assert "umap-learn" in str(exc_info.value)
    monkeypatch.undo()

    pytest.importorskip("umap")
    result = project_style_umap(
        dataset_root=smoke_dataset,
        manifest_dir=smoke_manifest,
        weights_dir=weights_dir,
        output_dir=tmp_path / "umap_out",
        split="validation",
        max_samples=4,
        n_neighbors=3,
    )
    assert result["sample_count"] == 4
    assert Path(result["umap_json"]).is_file()
    assert Path(result["umap_image"]).is_file()


def test_vit_style_encoder_uses_vit_b16_with_positional_encoding() -> None:
    """IL657R：风格编码器对齐 ViT-B/16（768 维 + 位置编码）与 512 维投影头。"""

    import torch

    encoder = build_vit_style_encoder(pretrained=False)
    state = encoder.state_dict()
    positional = state["backbone.encoder.pos_embedding"]
    assert tuple(positional.shape) == (1, 197, STYLE_EMBEDDING_DIM)
    assert encoder.projection.in_features == 768
    assert encoder.projection.out_features == STYLE_VECTOR_DIM
    assert encoder.has_positional_encoding is True

    encoder.eval()
    with torch.no_grad():
        vector = encoder(torch.zeros(1, 3, 224, 224))
    assert tuple(vector.shape) == (1, STYLE_VECTOR_DIM)
    assert abs(float(vector.norm(dim=-1)[0]) - 1.0) < 1e-4

    with pytest.raises(ValueError, match="ViT-B/16"):
        build_vit_style_encoder(embedding_dim=256)


def test_pretrained_style_encoder_selects_224_imagenet1k_v1_weights(
    monkeypatch,
) -> None:
    """回归：ViT-B/16 预训练必须选 224 输入的 IMAGENET1K_V1，不能误用 384 的 SWAG_E2E_V1。"""

    import torchvision.models as tv_models
    from torchvision.models import ViT_B_16_Weights

    captured: dict[str, object] = {}

    def fake_vit_b_16(*, weights=None):
        captured["weights"] = weights
        raise RuntimeError("stop-before-constructing")

    monkeypatch.setattr(tv_models, "vit_b_16", fake_vit_b_16)
    with pytest.raises(StyleModelNotReady, match="预训练权重加载失败"):
        build_vit_style_encoder(pretrained=True)
    assert captured["weights"] is ViT_B_16_Weights.IMAGENET1K_V1
    assert str(ViT_B_16_Weights.IMAGENET1K_V1.transforms().crop_size) in {
        "[224]",
        "224",
    }
    swag = ViT_B_16_Weights.IMAGENET1K_SWAG_E2E_V1.transforms().crop_size
    assert swag != ViT_B_16_Weights.IMAGENET1K_V1.transforms().crop_size
