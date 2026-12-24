"""数据流水线、基线训练/评估与基线推理后端测试（P2-06~P2-12、P2-22、P3-26 降级路径）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services.inference import parse_prediction
from model.data.pipeline import build_dataset
from model.inference.app import InferenceSettings, create_app
from model.inference.backend import (
    HogSvmBackend,
    ModelNotReadyError,
    build_backend,
)
from model.scripts.make_smoke_dataset import _draw_synthetic
from model.utils.weights import WeightIntegrityError, require_weights, write_manifest


def test_pipeline_filters_duplicates_and_small_images(
    smoke_dataset: Path, smoke_manifest: Path
) -> None:
    quality = json.loads(
        (smoke_manifest / "quality_report.json").read_text(encoding="utf-8")
    )
    assert quality["input_count"] == 26  # 24 原始 + 1 重复 + 1 过小
    assert quality["kept_count"] == 24
    assert quality["duplicate_dropped_count"] == 1
    assert quality["rejected_count"] == 1
    assert "too_small" in quality["rejected"][0]["reason"]

    manifest = json.loads(
        (smoke_manifest / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["dataset_version"] == "dataset-v1"
    assert manifest["total_kept"] == 24
    assert manifest["by_sub_type"] == {
        "blue_and_white": 6,
        "famille_rose": 6,
        "su_xiu": 6,
        "xiang_xiu": 6,
    }
    assert manifest["splits"]["train"]["total"] == 16
    assert manifest["splits"]["validation"]["total"] == 4
    assert manifest["splits"]["test"]["total"] == 4
    for filename in ("train.jsonl", "validation.jsonl", "test.jsonl"):
        lines = (smoke_manifest / filename).read_text(encoding="utf-8").splitlines()
        assert all(json.loads(line)["image"] for line in lines)
        assert all("dhash" in json.loads(line) for line in lines)


def test_pipeline_annotations_input_and_errors(
    smoke_dataset: Path, tmp_path: Path
) -> None:
    annotations = tmp_path / "annotations.jsonl"
    rows = [
        {
            "sample_id": "S1",
            "image": "ceramic/blue_and_white/blue_and_white_001.jpg",
            "craft_type": "ceramic",
            "sub_type": "blue_and_white",
            "style_tags": ["traditional_pattern"],
        },
        {
            "sample_id": "S2",
            "image": "ceramic/blue_and_white/blue_and_white_002.jpg",
            "craft_type": "ceramic",
            "sub_type": "blue_and_white",
            "style_tags": [],
        },
    ]
    annotations.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "out"
    manifest = build_dataset(
        smoke_dataset, output, annotations_path=annotations, seed=1
    )
    assert manifest["total_kept"] == 2
    # 只有 2 条同类样本时训练/验证各 1、测试 0，不崩溃
    assert (
        manifest["splits"]["train"]["total"] == 1
        and manifest["splits"]["validation"]["total"] == 1
    )

    bad = tmp_path / "bad.jsonl"
    bad.write_text(
        json.dumps(
            {
                "sample_id": "S1",
                "image": "ceramic/blue_and_white/blue_and_white_001.jpg",
                "craft_type": "ceramic",
                "sub_type": "su_xiu",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        build_dataset(smoke_dataset, tmp_path / "out2", annotations_path=bad)


def test_baseline_training_evaluation_and_manifest(baseline_run: dict) -> None:
    output, weights_dir, metrics = (
        baseline_run["output"],
        baseline_run["weights_dir"],
        baseline_run["metrics"],
    )
    assert (weights_dir / "hog_svm.npz").is_file()
    assert (weights_dir / "manifest.json").is_file()
    assert (output / "baseline_metrics.json").is_file()
    assert (output / "baseline_report.md").is_file()
    assert require_weights(weights_dir)["model_type"] == "hog_svm_baseline"
    assert set(metrics["test"]["labels"]) == {
        "blue_and_white",
        "famille_rose",
        "su_xiu",
        "xiang_xiu",
    }
    assert metrics["test"]["sample_count"] == 4
    assert 0.0 <= metrics["test"]["accuracy"] <= 1.0
    assert metrics["validation"]["sample_count"] == 4
    assert "error_analysis" in metrics
    report_text = (output / "baseline_report.md").read_text(encoding="utf-8")
    assert "合成冒烟" in report_text and "不代表真实工艺分类效果" in report_text


def test_hog_svm_backend_and_infer_contract(baseline_run: dict) -> None:
    weights_dir = baseline_run["weights_dir"]
    backend = build_backend("hog_svm", weights_dir)
    assert isinstance(backend, HogSvmBackend)
    auto_backend = build_backend("auto", weights_dir)
    assert isinstance(auto_backend, HogSvmBackend)
    assert auto_backend.readiness() == (True, "ok")

    image = _draw_synthetic(("embroidery", "su_xiu"), 12, size=320)
    result = backend.predict(image)
    assert result["craft_type"] == "embroidery"
    assert result["sub_type"] == "su_xiu"
    assert (
        result["degraded"] is True
        and "baseline_model_without_style_head" in result["degradation_reasons"]
    )

    import io

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    raw = buffer.getvalue()

    async def fetcher(url: str) -> bytes:
        return raw

    app = create_app(
        InferenceSettings(
            weights_dir=str(weights_dir), backend="hog_svm", api_token="tok"
        ),
        backend=backend,
        image_fetcher=fetcher,
    )
    with TestClient(app) as client:
        response = client.post(
            "/infer",
            headers={"X-Internal-Token": "tok"},
            json={
                "work_id": 3,
                "images": [
                    {"image_id": 1, "url": "http://backend/a.jpg", "is_primary": True}
                ],
                "vl_image_limit": 1,
                "tasks": ["classify"],
            },
        )
    assert response.status_code == 200, response.text
    prediction = parse_prediction(response.json()["prediction"])
    assert prediction.craft_type in {"ceramic", "embroidery"}
    assert (
        0.0 <= prediction.craft_confidence <= 1.0
        and 0.0 <= prediction.sub_confidence <= 1.0
    )
    assert prediction.degraded is True
    assert prediction.model_versions["image_model"] == "baseline-hog-svm-v1"


def test_backend_not_ready_and_tampered_weights(
    tmp_path: Path, baseline_run: dict
) -> None:
    empty = tmp_path / "empty_weights"
    empty.mkdir()
    for name in ("onnx", "torch", "hog_svm", "auto"):
        with pytest.raises((ModelNotReadyError, WeightIntegrityError)):
            build_backend(name, empty)
    with pytest.raises(ModelNotReadyError):
        build_backend("unknown", empty)

    # 篡改已训练权重后必须校验失败，不允许带着被篡改的权重就绪
    tampered = tmp_path / "tampered"
    tampered.mkdir()
    for item in baseline_run["weights_dir"].iterdir():
        (tampered / item.name).write_bytes(item.read_bytes())
    (tampered / "hog_svm.npz").write_bytes(b"tampered")
    with pytest.raises(WeightIntegrityError):
        build_backend("hog_svm", tampered)

    # 清单缺少标签映射时 ONNX/基线后端拒绝加载
    odd = tmp_path / "odd"
    odd.mkdir()
    (odd / "hog_svm.npz").write_bytes(b"not-npz")
    manifest = {
        "model_version": "v0",
        "files": {"hog_svm.npz": {"sha256": "0" * 64, "size": 8}},
    }
    write_manifest(odd, manifest)
    with pytest.raises(WeightIntegrityError):
        build_backend("hog_svm", odd)


def test_build_dataset_defaults_discover_layout(
    smoke_dataset: Path, tmp_path: Path
) -> None:
    output = tmp_path / "discovered"
    manifest = build_dataset(smoke_dataset, output)
    assert manifest["total_kept"] == 24
    # 重复构建结果稳定（同 seed 同划分）
    again = build_dataset(smoke_dataset, tmp_path / "discovered2")
    assert [
        json.loads(line)["sample_id"]
        for line in (output / "test.jsonl").read_text(encoding="utf-8").splitlines()
    ] == [
        json.loads(line)["sample_id"]
        for line in (tmp_path / "discovered2" / "test.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert again["splits"] == manifest["splits"]


def test_image_decode_error_on_missing_file() -> None:
    from model.utils.image import ImageDecodeError, load_rgb

    with pytest.raises((ImageDecodeError, OSError)):
        load_rgb("definitely-missing-file.jpg")
