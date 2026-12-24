"""数据工具与指标测试：图片解码/预处理、dHash 去重、分层划分、标注一致率、增强、指标与权重校验。"""

from __future__ import annotations

import io
import json
import random
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from model.data.annotation import Annotation, agreement_report, cohen_kappa
from model.data.augment import augment_image, augmentation_plan
from model.scripts.make_smoke_dataset import _draw_synthetic
from model.utils.hashing import (
    HashRecord,
    dhash64,
    dhash_hex,
    duplicate_report,
    hamming_distance,
)
from model.utils.image import (
    ImageDecodeError,
    decode_image_bytes,
    image_blur_score,
    load_rgb,
    preprocess_batch,
    preprocess_image,
    resize_center_crop,
)
from model.utils.metrics import classification_report, error_analysis, top_k_accuracy
from model.utils.splits import split_summary, stratified_split
from model.utils.weights import (
    WeightIntegrityError,
    build_manifest,
    require_weights,
    verify_weights,
    write_manifest,
)


def _jpeg_bytes(image: Image.Image, **save_kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", **save_kwargs)
    return buffer.getvalue()


def test_decode_image_bytes_accepts_valid_and_rejects_invalid() -> None:
    image = _draw_synthetic(("ceramic", "blue_and_white"), 1, size=320)
    raw = _jpeg_bytes(image)
    decoded = decode_image_bytes(raw)
    assert decoded.size == (320, 320) and decoded.mode == "RGB"

    with pytest.raises(ImageDecodeError):
        decode_image_bytes(b"")
    with pytest.raises(ImageDecodeError):
        decode_image_bytes(b"not-an-image")
    with pytest.raises(ImageDecodeError):
        decode_image_bytes(raw[: len(raw) // 3])
    tiny = _jpeg_bytes(Image.new("RGB", (32, 32), (10, 10, 10)))
    with pytest.raises(ImageDecodeError):
        decode_image_bytes(tiny)
    gif = io.BytesIO()
    Image.new("P", (64, 64)).save(gif, format="GIF")
    with pytest.raises(ImageDecodeError):
        decode_image_bytes(gif.getvalue())


def test_preprocess_shapes_and_normalization() -> None:
    image = _draw_synthetic(("embroidery", "su_xiu"), 2, size=300)
    chw = preprocess_image(image)
    assert chw.shape == (3, 224, 224) and chw.dtype == np.float32
    # 标准化后均值接近 ImageNet 均值偏移（同一纯色图应约为相反数）
    white = Image.new("RGB", (300, 300), (255, 255, 255))
    normalized = preprocess_image(white)
    mean = np.asarray([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
    std = np.asarray([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)
    expected = np.broadcast_to((1.0 - mean) / std, normalized.shape)
    np.testing.assert_allclose(normalized, expected, atol=1e-3)
    assert resize_center_crop(Image.new("RGB", (800, 400)), 224).size == (224, 224)
    batch = preprocess_batch([image, white])
    assert batch.shape == (2, 3, 224, 224)
    with pytest.raises(ValueError):
        preprocess_batch([])


def test_blur_score_separates_sharp_and_flat_images() -> None:
    sharp = _draw_synthetic(("ceramic", "blue_and_white"), 3, size=320)
    flat = Image.new("RGB", (320, 320), (128, 128, 128))
    assert image_blur_score(sharp) > image_blur_score(flat)


def test_dhash_similarity_and_duplicate_report() -> None:
    first = _draw_synthetic(("ceramic", "blue_and_white"), 4, size=320)
    duplicate = first.copy()
    other = _draw_synthetic(("embroidery", "su_xiu"), 5, size=320)
    assert dhash64(first) == dhash64(duplicate)
    assert dhash_hex(first) == dhash_hex(duplicate) and len(dhash_hex(first)) == 16
    assert hamming_distance(dhash64(first), dhash64(duplicate)) == 0
    assert hamming_distance(dhash64(first), dhash64(other)) > 5

    records = [
        HashRecord("S1", dhash_hex(first), "a.jpg"),
        HashRecord("S2", dhash_hex(duplicate), "b.jpg"),
        HashRecord("S3", dhash_hex(other), "c.jpg"),
    ]
    report = duplicate_report(records, threshold=5)
    assert report["duplicate_count"] == 1
    assert report["duplicate_groups"] == [{"keep": "S1", "duplicates": ["S2"]}]


def test_stratified_split_ratios_and_small_counts() -> None:
    items = [
        {
            "sample_id": f"S{index:03d}",
            "sub_type": "blue_and_white" if index % 2 == 0 else "su_xiu",
        }
        for index in range(1, 41)
    ]
    splits = stratified_split(items, ratios=(0.7, 0.15, 0.15), seed=7)
    assert (
        len(splits["train"]) == 28
        and len(splits["validation"]) == 6
        and len(splits["test"]) == 6
    )
    assert sum(len(value) for value in splits.values()) == 40
    assert {item["sample_id"] for value in splits.values() for item in value} == {
        item["sample_id"] for item in items
    }
    summary = split_summary(splits)
    assert summary["train"]["by_label"] == {"blue_and_white": 14, "su_xiu": 14}
    # 分层确定性：同一 seed 结果一致，不同 seed 一般不同
    again = stratified_split(items, ratios=(0.7, 0.15, 0.15), seed=7)
    assert [item["sample_id"] for item in again["test"]] == [
        item["sample_id"] for item in splits["test"]
    ]

    tiny = stratified_split(
        [{"sample_id": "a", "sub_type": "x"}, {"sample_id": "b", "sub_type": "x"}]
    )
    assert (
        len(tiny["train"]) == 1 and len(tiny["validation"]) == 1 and tiny["test"] == []
    )
    with pytest.raises(ValueError):
        stratified_split([{"sample_id": "a"}])
    with pytest.raises(ValueError):
        stratified_split(items, ratios=(0.5, 0.5, 0.0))


def test_annotation_validation_and_agreement_report() -> None:
    valid = Annotation.from_dict(
        {
            "sample_id": "S1",
            "craft_type": "ceramic",
            "sub_type": "blue_and_white",
            "annotator": "a",
            "style_tags": ["traditional_pattern", "traditional_pattern"],
        }
    )
    assert valid.style_tags == ["traditional_pattern"]
    with pytest.raises(ValueError):
        Annotation.from_dict(
            {
                "sample_id": "S1",
                "craft_type": "ceramic",
                "sub_type": "su_xiu",
                "annotator": "a",
            }
        )
    with pytest.raises(ValueError):
        Annotation.from_dict(
            {"sample_id": "S1", "craft_type": "jade", "sub_type": "x", "annotator": "a"}
        )

    base = [
        ("S1", "blue_and_white"),
        ("S2", "blue_and_white"),
        ("S3", "famille_rose"),
        ("S4", "su_xiu"),
        ("S5", "xiang_xiu"),
        ("S6", "su_xiu"),
        ("S7", "xiang_xiu"),
        ("S8", "famille_rose"),
        ("S9", "blue_and_white"),
        ("S10", "su_xiu"),
    ]
    a = [
        Annotation(
            sample_id,
            {
                "blue_and_white": "ceramic",
                "famille_rose": "ceramic",
                "su_xiu": "embroidery",
                "xiang_xiu": "embroidery",
            }[sub],
            sub,
            "a",
        )
        for sample_id, sub in base
    ]
    b = [
        Annotation(
            sample_id,
            item.craft_type,
            item.sub_type if sample_id != "S3" else "blue_and_white",
            "b",
        )
        for sample_id, item in zip(
            [sample_id for sample_id, _ in base], a, strict=False
        )
    ]
    report = agreement_report(a, b)
    assert report["sample_count"] == 10 and report["agreed_count"] == 9
    assert report["agreement_rate"] == 0.9 and report["meets_threshold"] is True
    assert report["disagreements"] == [
        {
            "sample_id": "S3",
            "annotator_a": "famille_rose",
            "annotator_b": "blue_and_white",
        }
    ]
    assert -1.0 <= report["cohen_kappa"] <= 1.0
    assert cohen_kappa(["x", "x", "y"], ["x", "x", "y"]) == 1.0
    with pytest.raises(ValueError):
        agreement_report(a, b[:5])
    with pytest.raises(ValueError):
        cohen_kappa(["x"], ["x", "y"])


def test_augment_deterministic_and_plan() -> None:
    image = _draw_synthetic(("embroidery", "su_xiu"), 6, size=320)
    first = augment_image(image, random.Random(42))
    second = augment_image(image, random.Random(42))
    assert first.size == (224, 224)
    assert np.array_equal(np.asarray(first), np.asarray(second))
    plan = augmentation_plan(epochs=2)
    assert len(plan) == 2 and plan[0]["seed"] != plan[1]["seed"]


def test_metrics_and_error_analysis() -> None:
    report = classification_report(
        ["a", "a", "b", "b"], ["a", "b", "b", "b"], ["a", "b"]
    )
    assert report["accuracy"] == 0.75
    assert report["per_label"]["a"] == {
        "precision": 1.0,
        "recall": 0.5,
        "f1": 0.6667,
        "support": 2,
    }
    assert report["per_label"]["b"] == {
        "precision": 0.6667,
        "recall": 1.0,
        "f1": 0.8,
        "support": 2,
    }
    assert report["macro_f1"] == round((0.6667 + 0.8) / 2, 4)
    assert report["confusion_matrix"] == [[1, 1], [0, 2]]
    with pytest.raises(ValueError):
        classification_report([], [], ["a"])
    with pytest.raises(ValueError):
        classification_report(["a", "z"], ["a", "a"], ["a"])

    samples = [
        {"sample_id": "1", "image": "1.jpg"},
        {"sample_id": "2", "image": "2.jpg"},
    ]
    analysis = error_analysis(samples, ["a", "a"], ["a", "b"])
    assert (
        analysis["misclassified_count"] == 1 and analysis["misclassified_rate"] == 0.5
    )
    assert analysis["top_confusions"] == [{"true": "a", "predicted": "b", "count": 1}]
    assert top_k_accuracy([[0.7, 0.2, 0.1], [0.2, 0.3, 0.5]], [1, 2], k=2) == 1.0


def test_weight_manifest_verification(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    weights.mkdir()
    (weights / "model.bin").write_bytes(b"fake-weights-v1")
    manifest = build_manifest(weights, model_version="v-test", extra={"note": "test"})
    write_manifest(weights, manifest)
    result = verify_weights(weights)
    assert result["ok"] is True and result["model_version"] == "v-test"
    assert "model.bin" in manifest["files"]
    assert require_weights(weights)["model_version"] == "v-test"

    (weights / "model.bin").write_bytes(b"tampered")
    result = verify_weights(weights)
    assert result["ok"] is False and result["mismatched"] == ["model.bin"]
    with pytest.raises(WeightIntegrityError):
        require_weights(weights)

    (weights / "model.bin").unlink()
    result = verify_weights(weights)
    assert result["ok"] is False and result["missing"] == ["model.bin"]
    with pytest.raises(WeightIntegrityError):
        require_weights(weights)

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(WeightIntegrityError):
        require_weights(empty)


def test_load_rgb_from_file(tmp_path: Path) -> None:
    image = _draw_synthetic(("ceramic", "famille_rose"), 7, size=320)
    path = tmp_path / "sample.jpg"
    image.save(path, format="JPEG")
    loaded = load_rgb(path)
    assert loaded.size == (320, 320)
    assert json.loads(json.dumps({"ok": True})) == {"ok": True}
