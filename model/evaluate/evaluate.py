"""主模型评估（P2-17/P2-18/P2-20/P2-21）：测试集指标、混淆矩阵、错误分析与基线对比。

读取主模型权重清单与测试集清单，输出 JSON 与 Markdown 报告；
若提供基线评估结果则生成「基线 vs 主模型」对比；所有数值来自实际推理，不预填。
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from model.taxonomy import (
    CRAFT_SUB_TYPES,
    CRAFT_TYPES,
    SUB_TYPE_LABEL_NAMES,
)
from model.train.dataset import read_jsonl
from model.utils.image import load_rgb, preprocess_image
from model.utils.metrics import classification_report, error_analysis
from model.utils.weights import require_weights

TARGET_TOP1 = 0.80


def _softmax(values: np.ndarray) -> np.ndarray:
    shifted = values - values.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


def _load_torch_model(weights_dir: Path) -> tuple[Any, dict[str, Any]]:
    import torch

    from model.train.efficientnet_se import EfficientNetB0SE

    checkpoint_path = weights_dir / "efficientnet_b0_se.pt"
    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
    model = EfficientNetB0SE(
        num_craft=len(checkpoint["craft_labels"]),
        num_style=sum(len(tags) for tags in checkpoint["style_labels"].values()),
    )
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    return model, checkpoint


def evaluate_model(
    *,
    dataset_root: str | Path,
    manifest_dir: str | Path,
    weights_dir: str | Path,
    output_dir: str | Path,
    baseline_metrics: str | Path | None = None,
    split: str = "test",
    max_samples: int | None = None,
) -> dict[str, Any]:
    root = Path(dataset_root)
    manifest_path = Path(manifest_dir)
    weights_path = Path(weights_dir)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    require_weights(weights_path)

    items = read_jsonl(manifest_path / f"{split}.jsonl")
    if max_samples is not None:
        items = items[:max_samples]
    if not items:
        raise ValueError(f"{split} 划分没有样本，无法评估")

    import torch

    model, checkpoint = _load_torch_model(weights_path)
    craft_labels = list(checkpoint.get("craft_labels") or CRAFT_TYPES)
    subtype_by_craft = {craft: list(subs) for craft, subs in CRAFT_SUB_TYPES.items()}
    for craft, subs in (checkpoint.get("subtype_by_craft") or {}).items():
        if craft in subtype_by_craft:
            subtype_by_craft[craft] = list(subs)
    y_true: list[str] = []
    y_pred: list[str] = []
    craft_true: list[str] = []
    craft_pred: list[str] = []
    subtype_probs: list[np.ndarray] = []
    with torch.no_grad():
        for item in items:
            image: Image.Image = load_rgb(root / item["image"])
            batch = torch.from_numpy(preprocess_image(image)).float().unsqueeze(0)
            outputs = model(batch)
            craft_probabilities = _softmax(outputs["craft"].numpy()[0])
            craft_index = int(craft_probabilities.argmax())
            craft_type = craft_labels[craft_index]
            # 全 4 类子类概率 = 工艺大类概率 × 对应大类子类条件概率；
            # Top-1/Top-2 都在完整 4 类分布上比较，Top-2 不再退化为大类命中率（IL657O）。
            full_probabilities = cascade_subtype_probabilities(
                craft_probabilities,
                {
                    craft: _softmax(outputs["subtypes"][craft].numpy()[0])
                    for craft in craft_labels
                },
                subtype_by_craft,
            )
            predicted = SUB_TYPE_LABEL_NAMES[int(full_probabilities.argmax())]
            y_true.append(str(item["sub_type"]))
            y_pred.append(predicted)
            craft_true.append(str(item["craft_type"]))
            craft_pred.append(craft_type)
            subtype_probs.append(full_probabilities)

    labels = list(SUB_TYPE_LABEL_NAMES)
    report = classification_report(y_true, y_pred, labels)
    report["top_k"] = {
        "k2": round(
            sum(
                1
                for truth, row in zip(y_true, subtype_probs, strict=False)
                if SUB_TYPE_LABEL_NAMES.index(truth) in _top_k(row, 2)
            )
            / len(y_true),
            4,
        ),
        "method": "full_4class_cascade_probabilities",
    }
    craft_accuracy = round(
        sum(
            1
            for truth, predicted in zip(craft_true, craft_pred, strict=False)
            if truth == predicted
        )
        / len(craft_true),
        4,
    )
    analysis = error_analysis(items, y_true, y_pred)
    meets_target = report["accuracy"] >= TARGET_TOP1
    result: dict[str, Any] = {
        "model_version": str(
            checkpoint.get("model_version") or "efficientnet_b0_se-v3"
        ),
        "evaluated_at": datetime.now(UTC).isoformat(),
        "dataset_manifest": str(manifest_path),
        "split": split,
        "sample_count": len(items),
        "metrics": report,
        "craft_accuracy": craft_accuracy,
        "error_analysis": analysis,
        "target_top1": TARGET_TOP1,
        "meets_top1_target": meets_target,
    }
    if baseline_metrics is not None:
        baseline = json.loads(Path(baseline_metrics).read_text(encoding="utf-8"))
        baseline_test = baseline.get("test", {})
        result["baseline_comparison"] = {
            "baseline_model": baseline.get("model_version"),
            "baseline_accuracy": baseline_test.get("accuracy"),
            "baseline_macro_f1": baseline_test.get("macro_f1"),
            "main_accuracy": report["accuracy"],
            "main_macro_f1": report["macro_f1"],
            "accuracy_delta": round(
                report["accuracy"] - float(baseline_test.get("accuracy", 0.0)), 4
            ),
            "macro_f1_delta": round(
                report["macro_f1"] - float(baseline_test.get("macro_f1", 0.0)), 4
            ),
        }
    (out / "model_evaluation.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_md = _render_markdown(result)
    (out / "model_evaluation_report.md").write_text(report_md, encoding="utf-8")
    return result


def _top_k(row: np.ndarray, k: int) -> set[int]:
    order = np.argsort(row)[::-1][:k]
    return {int(index) for index in order}


def cascade_subtype_probabilities(
    craft_probabilities: np.ndarray,
    subtype_probabilities_by_craft: dict[str, np.ndarray],
    subtype_by_craft: dict[str, list[str]],
) -> np.ndarray:
    """把级联分类的概率合成为完整 4 子类联合分布：P(子类)=P(工艺大类)×P(子类|工艺大类)。"""

    full = np.zeros(len(SUB_TYPE_LABEL_NAMES), dtype=np.float64)
    for craft, sub_types in subtype_by_craft.items():
        conditional = np.asarray(
            subtype_probabilities_by_craft.get(craft, []), dtype=np.float64
        )
        if len(conditional) != len(sub_types):
            continue
        if craft not in CRAFT_TYPES:
            continue
        craft_index = CRAFT_TYPES.index(craft)
        craft_probability = (
            float(craft_probabilities[craft_index])
            if craft_index < len(craft_probabilities)
            else 0.0
        )
        for local_index, sub_type in enumerate(sub_types):
            full[SUB_TYPE_LABEL_NAMES.index(sub_type)] = (
                craft_probability * conditional[local_index]
            )
    return full


def _render_markdown(result: dict[str, Any]) -> str:
    metrics = result["metrics"]
    lines = [
        "# 模型评估报告（P2-17~P2-21）",
        "",
        f"- 模型版本：{result['model_version']}",
        f"- 评估时间（UTC）：{result['evaluated_at']}",
        f"- 数据集清单：{result['dataset_manifest']}；划分：{result['split']}；样本数：{result['sample_count']}",
        (
            f"- 子类 Top-1 准确率：{metrics['accuracy']}；macro-F1：{metrics['macro_f1']}；"
            f"Top-2 准确率（完整 4 类联合概率）：{metrics['top_k']['k2']}；"
            f"工艺大类准确率：{result.get('craft_accuracy')}"
        ),
        "- P0 目标（子类 Top-1 ≥ {}）：{}".format(
            result["target_top1"],
            (
                "达标"
                if result["meets_top1_target"]
                else "未达标（按 R-07/RSK-03 如实报告，不调整口径）"
            ),
        ),
        "",
        "| 子类 | precision | recall | f1 | support |",
        "| --- | --- | --- | --- | --- |",
    ]
    for label, item in metrics["per_label"].items():
        lines.append(
            f"| {label} | {item['precision']} | {item['recall']} | {item['f1']} | {item['support']} |"
        )
    lines.extend(
        [
            "",
            "## 混淆矩阵",
            "",
            "| 真实 \\\\ 预测 | " + " | ".join(metrics["labels"]) + " |",
        ]
    )
    lines.append("| --- | " + " | ".join("---" for _ in metrics["labels"]) + " |")
    for label, row in zip(metrics["labels"], metrics["confusion_matrix"], strict=False):
        lines.append(f"| {label} | " + " | ".join(str(value) for value in row) + " |")
    comparison = result.get("baseline_comparison")
    if comparison:
        lines.extend(
            [
                "",
                "## 基线 vs 主模型（测试集）",
                "",
                "| 模型 | accuracy | macro-F1 |",
                "| --- | --- | --- |",
                (
                    f"| 基线 {comparison['baseline_model']} | {comparison['baseline_accuracy']} | "
                    f"{comparison['baseline_macro_f1']} |"
                ),
                f"| 主模型 | {comparison['main_accuracy']} | {comparison['main_macro_f1']} |",
                f"| 差值（主模型-基线） | {comparison['accuracy_delta']} | {comparison['macro_f1_delta']} |",
            ]
        )
    analysis = result["error_analysis"]
    lines.extend(
        [
            "",
            "## 错误分析",
            "",
            f"- 错分样本数：{analysis['misclassified_count']}（错分率 {analysis['misclassified_rate']}）",
        ]
    )
    if analysis["top_confusions"]:
        lines.extend(["", "| 真实子类 | 预测子类 | 次数 |", "| --- | --- | --- |"])
        for item in analysis["top_confusions"]:
            lines.append(f"| {item['true']} | {item['predicted']} | {item['count']} |")
    else:
        lines.append("- 无错分混淆对。")
    lines.extend(
        [
            "",
            (
                "> 说明：本报告由 `model.evaluate.evaluate` 实际推理生成；"
                "若使用合成冒烟数据，仅用于验证训练/评估链路，不作为真实数据集指标。"
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(description="评估 EfficientNet-B0 + SE 主模型")
    parser.add_argument("--dataset-root", required=True)
    parser.add_argument("--manifest-dir", required=True)
    parser.add_argument("--weights-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--baseline-metrics", default=None)
    parser.add_argument("--split", default="test")
    parser.add_argument("--max-samples", type=int, default=None)
    args = parser.parse_args(argv)
    result = evaluate_model(
        dataset_root=args.dataset_root,
        manifest_dir=args.manifest_dir,
        weights_dir=args.weights_dir,
        output_dir=args.output_dir,
        baseline_metrics=args.baseline_metrics,
        split=args.split,
        max_samples=args.max_samples,
    )
    print(json.dumps({"accuracy": result["metrics"]["accuracy"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
