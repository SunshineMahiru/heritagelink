"""模型测试公共夹具：合成冒烟数据集、流水线清单与基线训练结果（会话级复用）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from model.baseline.hog_svm import train_and_evaluate_baseline
from model.data.pipeline import build_dataset
from model.scripts.make_smoke_dataset import generate


@pytest.fixture(scope="session")
def smoke_dataset(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("smoke_dataset")
    generate(root, per_class=6, seed=20261224)
    return root


@pytest.fixture(scope="session")
def smoke_manifest(smoke_dataset: Path, tmp_path_factory) -> Path:
    output = tmp_path_factory.mktemp("smoke_manifest")
    build_dataset(smoke_dataset, output)
    return output


@pytest.fixture(scope="session")
def baseline_run(smoke_dataset: Path, smoke_manifest: Path, tmp_path_factory) -> dict:
    output = tmp_path_factory.mktemp("smoke_baseline")
    metrics = train_and_evaluate_baseline(
        dataset_root=smoke_dataset,
        manifest_dir=smoke_manifest,
        output_dir=output,
        epochs=8,
        seed=20261224,
    )
    return {"output": output, "weights_dir": output / "weights", "metrics": metrics}
