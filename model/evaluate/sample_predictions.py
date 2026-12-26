"""逐样本预测概率/置信度导出（TD-05 低置信度分档数据源）。

用已训练的主模型权重对测试集/验证集逐张推理，输出每张图片的：
- 真实子类、预测子类、置信度（默认 ``predicted``/``confidence`` 与推理服务
  ``/infer`` 的 ``sub_type``/``sub_confidence`` 口径一致：按工艺头预测结果路由到
  对应子类分类器后的 softmax 条件概率最大值）；
- 同时保留完整 4 类联合概率 ``P(工艺大类)×P(子类|工艺大类)`` 下的
  ``joint_predicted``/``joint_confidence``（与 `evaluate.py` Top-1/Top-2 评估口径一致）
  以及 4 个子类联合概率、工艺预测与置信度；
- 按 ``<0.6``、``0.6~0.8``、``>=0.8`` 汇总两个口径的分档样本，供 TD-05 清单直接引用。

该脚本只读取权重/图片并写出导出文件，不修改数据标签、模型权重或评估指标。
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from model.evaluate.evaluate import (
    _load_torch_model,
    _softmax,
    cascade_subtype_probabilities,
)
from model.taxonomy import CRAFT_SUB_TYPES, CRAFT_TYPES, SUB_TYPE_LABEL_NAMES
from model.train.dataset import read_jsonl
from model.utils.image import load_rgb, preprocess_image
from model.utils.weights import require_weights

CONFIDENCE_BINS = (
    ("lt_0.6", 0.0, 0.6),
    ("0.6_to_0.8", 0.6, 0.8),
    ("ge_0.8", 0.8, 1.0000001),
)

CSV_COLUMNS = [
    "split",
    "sample_id",
    "image",
    "true_craft",
    "craft_pred",
    "craft_confidence",
    "true_sub_type",
    "predicted",
    "confidence",
    "correct",
    "joint_predicted",
    "joint_confidence",
    "joint_correct",
    "top2_predicted",
    "top2_joint_confidence",
    "prob_blue_and_white",
    "prob_famille_rose",
    "prob_su_xiu",
    "prob_xiang_xiu",
]


def build_sample_row(
    *,
    split: str,
    item: dict[str, Any],
    craft_probs: np.ndarray,
    conditional_probs_by_craft: dict[str, np.ndarray],
    craft_labels: list[str],
    subtype_by_craft: dict[str, list[str]],
    craft_confidence_digits: int = 6,
) -> dict[str, Any]:
    """由一张图的模型输出概率构建导出行（纯函数，供单测与批量推理共用）。"""

    prob = np.asarray(craft_probs, dtype=np.float64)
    craft_index = int(prob.argmax())
    craft_pred = str(craft_labels[craft_index])
    craft_confidence = float(prob[craft_index])
    conditional = {
        craft: np.asarray(values, dtype=np.float64)
        for craft, values in conditional_probs_by_craft.items()
    }
    joint = cascade_subtype_probabilities(prob, conditional, subtype_by_craft)
    joint_order = np.argsort(joint)[::-1]
    joint_index = int(joint_order[0])
    top2_index = int(joint_order[1])
    joint_pred = SUB_TYPE_LABEL_NAMES[joint_index]

    routed = conditional.get(craft_pred)
    if routed is None or len(routed) != len(subtype_by_craft.get(craft_pred, [])):
        raise ValueError(f"缺少工艺 {craft_pred} 的子类条件概率")
    sub_names = subtype_by_craft[craft_pred]
    cond_index = int(np.argmax(routed))
    predicted = sub_names[cond_index]
    confidence = float(routed[cond_index])

    true_sub = str(item["sub_type"])
    row: dict[str, Any] = {
        "split": split,
        "sample_id": str(item["sample_id"]),
        "image": str(item["image"]),
        "true_craft": str(item["craft_type"]),
        "craft_pred": craft_pred,
        "craft_confidence": round(craft_confidence, craft_confidence_digits),
        "true_sub_type": true_sub,
        "predicted": predicted,
        "confidence": round(confidence, 6),
        "correct": predicted == true_sub,
        "joint_predicted": joint_pred,
        "joint_confidence": round(float(joint[joint_index]), 6),
        "joint_correct": joint_pred == true_sub,
        "top2_predicted": SUB_TYPE_LABEL_NAMES[top2_index],
        "top2_joint_confidence": round(float(joint[top2_index]), 6),
    }
    for name in SUB_TYPE_LABEL_NAMES:
        row[f"prob_{name}"] = round(float(joint[SUB_TYPE_LABEL_NAMES.index(name)]), 6)
    return row


def _bin_for(value: float) -> str:
    for name, low, high in CONFIDENCE_BINS:
        if low <= value < high:
            return name
    return "ge_0.8"


def summarize_predictions(rows: list[dict[str, Any]], split: str) -> dict[str, Any]:
    """汇总一个划分的准确率、错分与两个置信度口径的分档名单。"""

    def _bins(field: str) -> dict[str, dict[str, Any]]:
        payload: dict[str, dict[str, Any]] = {}
        for name, _, _ in CONFIDENCE_BINS:
            matched = [row for row in rows if _bin_for(float(row[field])) == name]
            payload[name] = {
                "count": len(matched),
                "sample_ids": [row["sample_id"] for row in matched],
            }
        return payload

    total = len(rows)
    errors = [row for row in rows if not row["correct"]]
    joint_errors = [row for row in rows if not row["joint_correct"]]
    return {
        "split": split,
        "sample_count": total,
        "api_conditional": {
            "correct_count": total - len(errors),
            "accuracy": round((total - len(errors)) / total, 4) if total else 0.0,
            "confidence_bins": _bins("confidence"),
        },
        "eval_joint": {
            "correct_count": total - len(joint_errors),
            "accuracy": round((total - len(joint_errors)) / total, 4) if total else 0.0,
            "confidence_bins": _bins("joint_confidence"),
        },
        "craft_accuracy": (
            round(
                sum(1 for row in rows if row["craft_pred"] == row["true_craft"])
                / total,
                4,
            )
            if total
            else 0.0
        ),
        "errors": [
            {
                "sample_id": row["sample_id"],
                "true": row["true_sub_type"],
                "predicted": row["predicted"],
                "confidence": row["confidence"],
                "joint_predicted": row["joint_predicted"],
                "joint_confidence": row["joint_confidence"],
            }
            for row in errors
        ],
    }


def export_sample_predictions(
    *,
    dataset_root: str | Path,
    manifest_dir: str | Path,
    weights_dir: str | Path,
    output_dir: str | Path,
    splits: tuple[str, ...] = ("test", "validation"),
) -> dict[str, Any]:
    """逐划分推理并写出 CSV/JSON 与 summary.json；返回 summary。"""

    root = Path(dataset_root)
    manifest_path = Path(manifest_dir)
    weights_path = Path(weights_dir)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest = require_weights(weights_path)

    import torch

    model, checkpoint = _load_torch_model(weights_path)
    craft_labels = list(checkpoint.get("craft_labels") or CRAFT_TYPES)
    subtype_by_craft = {craft: list(subs) for craft, subs in CRAFT_SUB_TYPES.items()}
    for craft, subs in (checkpoint.get("subtype_by_craft") or {}).items():
        if craft in subtype_by_craft:
            subtype_by_craft[craft] = list(subs)

    summary: dict[str, Any] = {
        "model_version": str(
            checkpoint.get("model_version") or manifest.get("model_version")
        ),
        "weights_dir": str(weights_path),
        "weights_manifest": {
            "model_version": manifest.get("model_version"),
            "style_head_trained": manifest.get("style_head_trained"),
            "best_epoch": manifest.get("best_epoch"),
            "best_val_accuracy": manifest.get("best_val_accuracy"),
            "files": {
                name: meta.get("sha256")
                for name, meta in (manifest.get("files") or {}).items()
            },
        },
        "dataset_manifest": str(manifest_path),
        "confidence_definition": {
            "confidence": (
                "API/inference 口径：按工艺头预测结果路由到对应子类分类器后 "
                "softmax 子类条件概率的最大值（与 /infer 的 sub_confidence 一致）"
            ),
            "joint_confidence": (
                "评估口径：完整 4 类联合概率 P(工艺大类)×P(子类|工艺大类) "
                "中预测子类的概率（与 evaluate.py Top-1 口径一致）"
            ),
            "bins": {
                "lt_0.6": "< 0.6",
                "0.6_to_0.8": "0.6 <= c < 0.8",
                "ge_0.8": ">= 0.8",
            },
        },
        "splits": {},
    }
    combined: list[dict[str, Any]] = []
    for split in splits:
        items = read_jsonl(manifest_path / f"{split}.jsonl")
        if not items:
            raise ValueError(f"{split} 划分没有样本，无法导出逐样本预测")
        rows: list[dict[str, Any]] = []
        with torch.no_grad():
            for item in items:
                image = load_rgb(root / str(item["image"]))
                batch = torch.from_numpy(preprocess_image(image)).float().unsqueeze(0)
                outputs = model(batch)
                craft_probs = _softmax(outputs["craft"].numpy()[0].astype(np.float64))
                conditional_by_craft = {
                    craft: _softmax(
                        outputs["subtypes"][craft].numpy()[0].astype(np.float64)
                    )
                    for craft in craft_labels
                }
                rows.append(
                    build_sample_row(
                        split=split,
                        item=item,
                        craft_probs=craft_probs,
                        conditional_probs_by_craft=conditional_by_craft,
                        craft_labels=craft_labels,
                        subtype_by_craft=subtype_by_craft,
                    )
                )
        csv_path = out / f"{split}_predictions.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row[key] for key in CSV_COLUMNS})
        (out / f"{split}_predictions.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        summary["splits"][split] = summarize_predictions(rows, split)
        combined.extend(rows)

    (out / "all_predictions.json").write_text(
        json.dumps(combined, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(description="导出逐样本预测概率与置信度（TD-05）")
    parser.add_argument("--dataset-root", required=True)
    parser.add_argument("--manifest-dir", required=True)
    parser.add_argument("--weights-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--splits", default="test,validation")
    args = parser.parse_args(argv)
    splits = tuple(part.strip() for part in args.splits.split(",") if part.strip())
    summary = export_sample_predictions(
        dataset_root=args.dataset_root,
        manifest_dir=args.manifest_dir,
        weights_dir=args.weights_dir,
        output_dir=args.output_dir,
        splits=splits,
    )
    print(
        json.dumps(
            {
                "model_version": summary["model_version"],
                "splits": {
                    name: {
                        "sample_count": info["sample_count"],
                        "api_conditional_accuracy": info["api_conditional"]["accuracy"],
                        "eval_joint_accuracy": info["eval_joint"]["accuracy"],
                        "api_conditional_bins": {
                            key: value["count"]
                            for key, value in info["api_conditional"][
                                "confidence_bins"
                            ].items()
                        },
                        "eval_joint_bins": {
                            key: value["count"]
                            for key, value in info["eval_joint"][
                                "confidence_bins"
                            ].items()
                        },
                    }
                    for name, info in summary["splits"].items()
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
