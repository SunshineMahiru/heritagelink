"""传统视觉基线（P2-12）：HOG 特征 + 线性 SVM（OvR hinge loss，SGD 优化，纯 numpy 实现）。

不依赖 scikit-learn / OpenCV，可在无 GPU 的 CPU 环境运行；输出与主模型一致的子类标签，
用于 P2-18「基线 vs 主模型」对比。真实数据未就绪时仅可用于流水线冒烟，不得当作正式指标。
"""

from __future__ import annotations

import json
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from model.utils.image import image_to_array, load_rgb
from model.utils.metrics import classification_report, error_analysis
from model.utils.weights import build_manifest, write_manifest

HOG_IMAGE_SIZE = 64
HOG_CELL = 8
HOG_BINS = 9


def hog_features(image: Image.Image) -> np.ndarray:
    """64×64 灰度图的 8×8 单元格、9 方向梯度直方图并做 2×2 块 L2 归一化（1764 维）。"""

    chw = image_to_array(image, size=HOG_IMAGE_SIZE)
    gray = 0.299 * chw[0] + 0.587 * chw[1] + 0.114 * chw[2]
    gx = np.zeros_like(gray)
    gy = np.zeros_like(gray)
    gx[:, 1:-1] = gray[:, 2:] - gray[:, :-2]
    gy[1:-1, :] = gray[2:, :] - gray[:-2, :]
    magnitude = np.hypot(gx, gy)
    angle = (np.degrees(np.arctan2(gy, gx)) % 180.0) / 180.0 * HOG_BINS
    cells = HOG_IMAGE_SIZE // HOG_CELL
    hist = np.zeros((cells, cells, HOG_BINS), dtype=np.float32)
    for row in range(cells):
        for col in range(cells):
            cell_mag = magnitude[
                row * HOG_CELL : (row + 1) * HOG_CELL,
                col * HOG_CELL : (col + 1) * HOG_CELL,
            ]
            cell_angle = angle[
                row * HOG_CELL : (row + 1) * HOG_CELL,
                col * HOG_CELL : (col + 1) * HOG_CELL,
            ]
            bins = np.floor(cell_angle).astype(int) % HOG_BINS
            np.add.at(hist[row, col], bins.ravel(), cell_mag.ravel())
    blocks = []
    for row in range(cells - 1):
        for col in range(cells - 1):
            block = hist[row : row + 2, col : col + 2, :].ravel()
            norm = float(np.linalg.norm(block) + 1e-6)
            blocks.append(block / norm)
    return np.concatenate(blocks).astype(np.float32)


def hog_features_from_path(path: str | Path) -> np.ndarray:
    return hog_features(load_rgb(path))


@dataclass
class LinearSVM:
    """多分类线性 SVM（One-vs-Rest，hinge loss + L2 正则，Pegasos 风格 SGD）。"""

    classes: list[str] = field(default_factory=list)
    weights: np.ndarray = field(
        default_factory=lambda: np.zeros((0, 0), dtype=np.float32)
    )
    bias: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    learning_rate: float = 0.05
    l2: float = 1e-4
    epochs: int = 40
    seed: int = 20261214

    def scores(self, features: np.ndarray) -> np.ndarray:
        matrix = np.atleast_2d(features)
        return matrix @ self.weights.T + self.bias

    def predict_scores(self, features: np.ndarray) -> tuple[list[str], np.ndarray]:
        raw = self.scores(features)
        shifted = raw - raw.max(axis=1, keepdims=True)
        exp = np.exp(shifted)
        probabilities = exp / exp.sum(axis=1, keepdims=True)
        labels = [self.classes[int(index)] for index in probabilities.argmax(axis=1)]
        return labels, probabilities

    def fit(self, features: np.ndarray, labels: Sequence[str]) -> LinearSVM:
        if len(features) != len(labels):
            raise ValueError("特征与标签数量不一致")
        if len(set(labels)) < 2:
            raise ValueError("训练样本至少需要两个类别")
        matrix = np.asarray(features, dtype=np.float32)
        targets = list(labels)
        self.classes = sorted(set(targets))
        class_index = {label: idx for idx, label in enumerate(self.classes)}
        rng = random.Random(self.seed)
        count, dim = matrix.shape
        self.weights = np.zeros((len(self.classes), dim), dtype=np.float32)
        self.bias = np.zeros(len(self.classes), dtype=np.float32)
        order = list(range(count))
        for epoch in range(self.epochs):
            rng.shuffle(order)
            # 随轮次衰减学习率，保证 SGD 收敛
            lr = self.learning_rate / (1.0 + 0.05 * epoch)
            for row in order:
                sample = matrix[row]
                target = class_index[targets[row]]
                for class_idx in range(len(self.classes)):
                    sign = 1.0 if class_idx == target else -1.0
                    margin = sign * float(
                        self.weights[class_idx] @ sample + self.bias[class_idx]
                    )
                    if margin < 1.0:
                        self.weights[class_idx] -= lr * (
                            self.l2 * self.weights[class_idx] - sign * sample
                        )
                        self.bias[class_idx] += lr * sign
                    else:
                        self.weights[class_idx] -= (
                            lr * self.l2 * self.weights[class_idx]
                        )
        return self

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            target,
            classes=np.asarray(self.classes),
            weights=self.weights,
            bias=self.bias,
            learning_rate=np.asarray(self.learning_rate),
            l2=np.asarray(self.l2),
            epochs=np.asarray(self.epochs),
            seed=np.asarray(self.seed),
        )
        return target

    @classmethod
    def load(cls, path: str | Path) -> LinearSVM:
        payload = np.load(Path(path), allow_pickle=False)
        return cls(
            classes=[str(item) for item in payload["classes"].tolist()],
            weights=payload["weights"].astype(np.float32),
            bias=payload["bias"].astype(np.float32),
            learning_rate=float(payload["learning_rate"]),
            l2=float(payload["l2"]),
            epochs=int(payload["epochs"]),
            seed=int(payload["seed"]),
        )


def _read_split(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            items.append(json.loads(line))
    return items


def _load_split_features(
    split_path: Path, dataset_root: Path, label_key: str = "sub_type"
) -> tuple[np.ndarray, list[str], list[dict[str, Any]]]:
    items = _read_split(split_path)
    if not items:
        raise ValueError(f"划分文件为空：{split_path}")
    features, labels, kept = [], [], []
    for item in items:
        image_path = dataset_root / item["image"]
        features.append(hog_features_from_path(image_path))
        labels.append(str(item[label_key]))
        kept.append(item)
    return np.stack(features, axis=0), labels, kept


def train_and_evaluate_baseline(
    *,
    dataset_root: str | Path,
    manifest_dir: str | Path,
    output_dir: str | Path,
    label_key: str = "sub_type",
    epochs: int = 40,
    seed: int = 20261214,
) -> dict[str, Any]:
    """读取流水线清单训练基线模型并在验证/测试集评估，写出权重清单与指标。"""

    root = Path(dataset_root)
    manifest_path = Path(manifest_dir)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    train_x, train_y, _ = _load_split_features(
        manifest_path / "train.jsonl", root, label_key
    )
    val_x, val_y, _ = _load_split_features(
        manifest_path / "validation.jsonl", root, label_key
    )
    test_x, test_y, test_samples = _load_split_features(
        manifest_path / "test.jsonl", root, label_key
    )

    model = LinearSVM(epochs=epochs, seed=seed).fit(train_x, train_y)
    weights_dir = out / "weights"
    weights_dir.mkdir(parents=True, exist_ok=True)
    model.save(weights_dir / "hog_svm.npz")
    manifest = build_manifest(
        weights_dir,
        model_version="baseline-hog-svm-v1",
        extra={
            "model_type": "hog_svm_baseline",
            "label_key": label_key,
            "labels": model.classes,
            "hog": {"image_size": HOG_IMAGE_SIZE, "cell": HOG_CELL, "bins": HOG_BINS},
        },
    )
    write_manifest(weights_dir, manifest)

    labels_space = sorted(set(train_y) | set(val_y) | set(test_y))
    val_pred, _ = model.predict_scores(val_x)
    test_pred, test_proba = model.predict_scores(test_x)
    metrics = {
        "model_version": "baseline-hog-svm-v1",
        "dataset_manifest": str(manifest_path),
        "train_count": len(train_y),
        "validation": classification_report(val_y, val_pred, labels_space),
        "test": classification_report(test_y, test_pred, labels_space),
        "error_analysis": error_analysis(test_samples, test_y, test_pred),
    }
    (out / "baseline_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report = [
        "# 基线模型评估（P2-12 / P2-18）",
        "",
        f"- 模型：HOG（{HOG_IMAGE_SIZE}×{HOG_IMAGE_SIZE}，{HOG_CELL}×{HOG_CELL} 单元，{HOG_BINS} 方向）"
        f" + 线性 SVM（OvR，{epochs} 轮 SGD）",
        f"- 训练样本：{len(train_y)}；验证样本：{len(val_y)}；测试样本：{len(test_y)}",
        f"- 验证集 accuracy：{metrics['validation']['accuracy']}；macro-F1：{metrics['validation']['macro_f1']}",
        f"- 测试集 accuracy：{metrics['test']['accuracy']}；macro-F1：{metrics['test']['macro_f1']}",
        "",
        "## 测试集分类报告",
        "",
        "| 类别 | precision | recall | f1 | support |",
        "| --- | --- | --- | --- | --- |",
    ]
    for label, item in metrics["test"]["per_label"].items():
        report.append(
            f"| {label} | {item['precision']} | {item['recall']} | {item['f1']} | {item['support']} |"
        )
    report.extend(
        [
            "",
            "> 说明：本报告由脚本根据实际评估结果生成；若数据集为合成冒烟数据，"
            "指标仅用于验证代码链路，不代表真实工艺分类效果。",
        ]
    )
    (out / "baseline_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    return metrics


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    import argparse

    parser = argparse.ArgumentParser(description="训练并评估 HOG + SVM 基线模型")
    parser.add_argument("--dataset-root", required=True)
    parser.add_argument("--manifest-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args(argv)
    metrics = train_and_evaluate_baseline(
        dataset_root=args.dataset_root,
        manifest_dir=args.manifest_dir,
        output_dir=args.output_dir,
    )
    print(
        json.dumps({"test_accuracy": metrics["test"]["accuracy"]}, ensure_ascii=False)
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
