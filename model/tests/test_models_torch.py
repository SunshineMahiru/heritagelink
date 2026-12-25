"""主模型（EfficientNet-B0 + SE）训练/评估/Grad-CAM 冒烟测试；缺少 torch 时整文件跳过。

注意：测试使用合成冒烟数据，只验证代码链路可运行，不代表真实数据集指标。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("torch")
import torch  # noqa: E402
from PIL import Image  # noqa: E402

from model.evaluate.evaluate import evaluate_model
from model.evaluate.gradcam import run_gradcam_for_image
from model.inference.backend import OnnxEfficientNetBackend, build_backend
from model.train.dataset import WorkImageDataset, read_jsonl
from model.train.efficientnet_se import (
    EfficientNetB0SE,
    SqueezeExcitation,
    build_efficientnet_b0_se,
)
from model.train.train import train_progressive
from model.utils.image import load_rgb
from model.utils.weights import require_weights


def test_efficientnet_se_forward_shapes_and_parameters() -> None:
    model = build_efficientnet_b0_se()
    assert isinstance(model, EfficientNetB0SE)
    se = SqueezeExcitation(32, 8)
    tensor = torch.randn(2, 32, 16, 16)
    assert se(tensor).shape == tensor.shape

    inputs = torch.randn(1, 3, 224, 224)
    outputs = model(inputs)
    assert outputs["craft"].shape == (1, 2)
    assert outputs["subtypes"]["ceramic"].shape == (1, 2)
    assert outputs["subtypes"]["embroidery"].shape == (1, 2)
    assert outputs["style"].shape == (1, 10)
    assert model.embedding(inputs).shape == (1, 1280)
    parameter_count = sum(parameter.numel() for parameter in model.parameters())
    assert parameter_count > 4_000_000


def test_torchvision_pretrained_state_dict_mapping() -> None:
    pytest.importorskip("torchvision")
    from torchvision.models import efficientnet_b0

    from model.train.efficientnet_se import map_torchvision_state_dict

    reference = efficientnet_b0(weights=None)
    model = build_efficientnet_b0_se()
    mapped = map_torchvision_state_dict(reference.state_dict())
    own_state = model.state_dict()
    assert mapped
    for key, tensor in mapped.items():
        assert key in own_state
        assert tuple(tensor.shape) == tuple(own_state[key].shape)
    incompatible = model.load_state_dict(mapped, strict=False)
    assert not incompatible.unexpected_keys
    assert all(key.startswith(("craft_head.", "subtype_heads.", "style_head.")) for key in incompatible.missing_keys)
    assert torch.equal(model.stem[0].weight, reference.features[0][0].weight)
    assert torch.equal(
        model.features[0].block[1].reduce.weight,
        reference.features[1][0].block[1].fc1.weight,
    )
    assert torch.equal(model.head_conv[0].weight, reference.features[8][0].weight)


def test_dataset_returns_tensors_and_style_targets(smoke_dataset: Path, smoke_manifest: Path) -> None:
    items = read_jsonl(smoke_manifest / "train.jsonl")
    dataset = WorkImageDataset(items, smoke_dataset, train=False)
    sample = dataset[0]
    assert sample["image"].shape == (3, 224, 224)
    assert 0 <= int(sample["craft"]) < 2 and 0 <= int(sample["subtype"]) < 4
    assert sample["style"].shape == (10,)


def test_progressive_training_evaluation_and_gradcam_smoke(
    smoke_dataset: Path, smoke_manifest: Path, baseline_run: dict, tmp_path: Path
) -> None:
    output = tmp_path / "main_model"
    summary = train_progressive(
        dataset_root=smoke_dataset,
        manifest_dir=smoke_manifest,
        output_dir=output,
        epochs_craft=1,
        epochs_subtype=1,
        batch_size=4,
        learning_rate=0.002,
        seed=20261224,
        device="cpu",
        export_onnx=True,
        max_train_samples=8,
        pretrained=False,
    )
    assert summary["train_count"] == 8
    assert summary["pretrained"] is False
    assert len(summary["history"]["stage1_craft"]) == 1
    assert len(summary["history"]["stage2_subtype"]) == 1
    stage2 = summary["history"]["stage2_subtype"][0]
    assert {
        "train_loss",
        "val_accuracy",
        "hard_sample_weight_max",
        "hard_sample_weight_mean",
    } <= set(stage2)
    assert 0.0 <= stage2["val_accuracy"] <= 1.0
    assert (tmp_path / "main_model" / "training_history.json").is_file()

    weights_dir = output / "weights"
    assert (weights_dir / "efficientnet_b0_se.pt").is_file()
    manifest = require_weights(weights_dir)
    assert manifest["model_type"] == "efficientnet_b0_se"
    assert "onnx_export_error" not in summary["history"], summary["history"].get("onnx_export_error")
    onnx_path = weights_dir / "efficientnet_b0_se.onnx"
    if onnx_path.is_file():
        from model.scripts.make_smoke_dataset import _draw_synthetic

        onnx_backend = build_backend("onnx", weights_dir)
        assert isinstance(onnx_backend, OnnxEfficientNetBackend)
        onnx_prediction = onnx_backend.predict(_draw_synthetic(("ceramic", "blue_and_white"), 99, size=320))
        assert onnx_prediction["craft_type"] in {"ceramic", "embroidery"}
        assert onnx_prediction["sub_type"] in {"blue_and_white", "famille_rose", "su_xiu", "xiang_xiu"}
        assert 0.0 <= onnx_prediction["sub_confidence"] <= 1.0

    evaluation = evaluate_model(
        dataset_root=smoke_dataset,
        manifest_dir=smoke_manifest,
        weights_dir=weights_dir,
        output_dir=tmp_path / "eval",
        baseline_metrics=Path(baseline_run["output"]) / "baseline_metrics.json",
        split="validation",
        max_samples=4,
    )
    assert evaluation["sample_count"] == 4
    assert 0.0 <= evaluation["metrics"]["accuracy"] <= 1.0
    assert evaluation["metrics"]["top_k"]["k2"] >= evaluation["metrics"]["accuracy"]
    assert evaluation["metrics"]["sample_count"] == 4
    assert "baseline_comparison" in evaluation
    assert (tmp_path / "eval" / "model_evaluation_report.md").is_file()
    report_json = json.loads((tmp_path / "eval" / "model_evaluation.json").read_text(encoding="utf-8"))
    assert report_json["metrics"]["accuracy"] == evaluation["metrics"]["accuracy"]

    image_path = smoke_dataset / "ceramic" / "blue_and_white" / "blue_and_white_001.jpg"
    gradcam = run_gradcam_for_image(
        weights_dir=weights_dir,
        image_path=image_path,
        output_path=tmp_path / "gradcam" / "overlay.png",
        target="blue_and_white",
    )
    assert Path(gradcam["output"]).is_file()
    assert gradcam["output"].endswith(".png")
    assert 0.0 <= gradcam["confidence"] <= 1.0
    assert gradcam["target"] == "blue_and_white"
    assert Image.open(gradcam["output"]).size == load_rgb(image_path).size


def test_gradcam_requires_weights(smoke_dataset: Path, tmp_path: Path) -> None:
    from model.utils.weights import WeightIntegrityError

    with pytest.raises((WeightIntegrityError, FileNotFoundError)):
        run_gradcam_for_image(
            weights_dir=tmp_path / "missing",
            image_path=smoke_dataset / "ceramic" / "blue_and_white" / "blue_and_white_001.jpg",
            output_path=tmp_path / "out.png",
        )
