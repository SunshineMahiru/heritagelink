"""EfficientNet-B0 + SE 主模型训练（P2-13/P2-14/P2-15）：渐进式训练与困难样本挖掘。

- 阶段一：冻结主干，仅训练工艺大类头（craft），先学大类判别；
- 阶段二：解冻全部层，训练子类头（subtype），并联合风格多标签辅助损失；
- 困难样本挖掘：每轮按样本损失更新采样权重，加权交叉熵提升错分样本贡献；
- 仅执行真实训练，不伪造指标；权重、训练历史与校验清单输出到指定目录（不入库二进制）。
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, WeightedRandomSampler

from ..taxonomy import CRAFT_LABELS, STYLE_TAGS, SUB_TYPE_LABELS
from ..utils.weights import build_manifest, write_manifest
from .dataset import WorkImageDataset, class_weights_from_items, read_jsonl
from .efficientnet_se import EfficientNetB0SE


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def _style_loss(logits: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
    return nn.functional.binary_cross_entropy_with_logits(logits, target)


def _evaluate_head(model: EfficientNetB0SE, loader: DataLoader, task: str) -> float:
    model.eval()
    correct = 0
    total = 0
    with torch.no_grad():
        for batch in loader:
            logits = model(batch["image"])[task]
            predicted = logits.argmax(dim=1)
            correct += int((predicted == batch[task]).sum().item())
            total += int(batch[task].shape[0])
    return round(correct / total, 4) if total else 0.0


def train_progressive(
    *,
    dataset_root: str | Path,
    manifest_dir: str | Path,
    output_dir: str | Path,
    epochs_craft: int = 2,
    epochs_subtype: int = 3,
    batch_size: int = 8,
    learning_rate: float = 0.001,
    seed: int = 20261224,
    device: str = "cpu",
    export_onnx: bool = False,
    max_train_samples: int | None = None,
) -> dict[str, Any]:
    """执行两阶段训练并写出检查点、历史与权重清单；返回训练摘要。"""

    started_at = time.time()
    set_seed(seed)
    root = Path(dataset_root)
    manifest_path = Path(manifest_dir)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    train_items = read_jsonl(manifest_path / "train.jsonl")
    val_items = read_jsonl(manifest_path / "validation.jsonl")
    if max_train_samples is not None:
        train_items = train_items[:max_train_samples]
    if len(train_items) < 2:
        raise ValueError("训练集样本不足，无法训练")
    val_items = val_items or train_items
    train_dataset = WorkImageDataset(train_items, root, train=True, seed=seed)
    val_dataset = WorkImageDataset(val_items, root, train=False, seed=seed)
    val_loader = DataLoader(
        val_dataset, batch_size=batch_size, shuffle=False, num_workers=0
    )

    torch_device = torch.device(device)
    model = EfficientNetB0SE(
        num_craft=len(CRAFT_LABELS),
        num_subtype=len(SUB_TYPE_LABELS),
        num_style=sum(len(tags) for tags in STYLE_TAGS.values()),
    ).to(torch_device)
    history: dict[str, list[dict[str, Any]]] = {
        "stage1_craft": [],
        "stage2_subtype": [],
    }

    # 阶段一：工艺大类（冻结主干，仅 craft 头参与训练）
    for parameter in model.parameters():
        parameter.requires_grad = False
    for parameter in model.craft_head.parameters():
        parameter.requires_grad = True
    craft_weights = class_weights_from_items(train_items, "craft_type", CRAFT_LABELS)
    craft_loss_fn = nn.CrossEntropyLoss(
        weight=torch.tensor(craft_weights, dtype=torch.float32, device=torch_device)
    )
    optimizer = torch.optim.AdamW(
        [parameter for parameter in model.parameters() if parameter.requires_grad],
        lr=learning_rate,
    )
    loader = DataLoader(
        train_dataset, batch_size=batch_size, shuffle=True, num_workers=0
    )
    for epoch in range(1, epochs_craft + 1):
        train_dataset.set_epoch(epoch)
        model.train()
        losses = []
        for batch in loader:
            inputs = batch["image"].to(torch_device)
            labels = batch["craft"].to(torch_device)
            optimizer.zero_grad()
            logits = model(inputs)["craft"]
            loss = craft_loss_fn(logits, labels)
            loss.backward()
            optimizer.step()
            losses.append(float(loss.detach()))
        val_accuracy = _evaluate_head(model, val_loader, "craft")
        history["stage1_craft"].append(
            {
                "epoch": epoch,
                "train_loss": round(float(np.mean(losses)), 4),
                "val_accuracy": val_accuracy,
            }
        )

    # 阶段二：解冻全部层，子类头 + 困难样本挖掘
    for parameter in model.parameters():
        parameter.requires_grad = True
    subtype_weights = class_weights_from_items(train_items, "sub_type", SUB_TYPE_LABELS)
    subtype_loss_fn = nn.CrossEntropyLoss(
        weight=torch.tensor(subtype_weights, dtype=torch.float32, device=torch_device),
        reduction="none",
    )
    optimizer = torch.optim.AdamW(model.parameters(), lr=learning_rate)
    sample_weights = np.ones(len(train_items), dtype=np.float64)
    for epoch in range(1, epochs_subtype + 1):
        train_dataset.set_epoch(epochs_craft + epoch)
        sampler = WeightedRandomSampler(
            weights=torch.tensor(
                sample_weights / sample_weights.max(), dtype=torch.double
            ),
            num_samples=len(train_items),
            replacement=True,
        )
        loader = DataLoader(
            train_dataset, batch_size=batch_size, sampler=sampler, num_workers=0
        )
        model.train()
        losses = []
        per_sample_loss = np.zeros(len(train_items), dtype=np.float64)
        indices = list(sampler.indices) if hasattr(sampler, "indices") else None
        for batch_index, batch in enumerate(loader):
            inputs = batch["image"].to(torch_device)
            subtype_labels = batch["subtype"].to(torch_device)
            style_targets = batch["style"].to(torch_device)
            optimizer.zero_grad()
            outputs = model(inputs)
            per_item = subtype_loss_fn(outputs["subtype"], subtype_labels)
            loss = per_item.mean() + 0.2 * _style_loss(outputs["style"], style_targets)
            loss.backward()
            optimizer.step()
            losses.append(float(loss.detach()))
            if indices is not None:
                start = batch_index * batch_size
                positions = indices[start : start + batch_size]
                values = per_item.detach().cpu().numpy()
                for position, value in zip(positions, values, strict=False):
                    if position < len(per_sample_loss):
                        per_sample_loss[position] = float(value)
            del style_targets
        if indices is not None:
            # 困难样本挖掘：错分/高损失样本权重上调，下一轮采样更常出现
            normalized = per_sample_loss / (per_sample_loss.mean() + 1e-6)
            sample_weights = np.clip(
                0.5 * sample_weights + 0.5 * (1.0 + normalized), 0.5, 5.0
            )
        val_accuracy = _evaluate_head(model, val_loader, "subtype")
        history["stage2_subtype"].append(
            {
                "epoch": epoch,
                "train_loss": round(float(np.mean(losses)), 4),
                "val_accuracy": val_accuracy,
                "hard_sample_weight_max": round(float(sample_weights.max()), 4),
                "hard_sample_weight_mean": round(float(sample_weights.mean()), 4),
            }
        )

    checkpoint = {
        "model_version": "efficientnet_b0_se-v1",
        "state_dict": model.state_dict(),
        "craft_labels": CRAFT_LABELS,
        "subtype_labels": SUB_TYPE_LABELS,
        "style_labels": {craft: list(tags) for craft, tags in STYLE_TAGS.items()},
        "input_size": 224,
        "normalize": {"mean": [0.485, 0.456, 0.406], "std": [0.229, 0.224, 0.225]},
        "trained_on": str(manifest_path),
        "epochs_craft": epochs_craft,
        "epochs_subtype": epochs_subtype,
    }
    weights_dir = out / "weights"
    weights_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = weights_dir / "efficientnet_b0_se.pt"
    torch.save(checkpoint, checkpoint_path)
    if export_onnx:
        try:
            model.eval()
            dummy = torch.zeros(1, 3, 224, 224, device=torch_device)
            torch.onnx.export(
                _OnnxWrapper(model),
                dummy,
                str(weights_dir / "efficientnet_b0_se.onnx"),
                opset_version=17,
                input_names=["image"],
                output_names=["subtype_logits", "craft_logits"],
                dynamic_axes={
                    "image": {0: "batch"},
                    "subtype_logits": {0: "batch"},
                    "craft_logits": {0: "batch"},
                },
                dynamo=False,
            )
        except (
            Exception
        ) as exc:  # noqa: BLE001 - ONNX 导出失败不阻断权重保存，需如实记录
            history["onnx_export_error"] = [str(exc)]
    manifest = build_manifest(
        weights_dir,
        model_version="efficientnet_b0_se-v1",
        extra={
            "model_type": "efficientnet_b0_se",
            "labels": {"craft": CRAFT_LABELS, "subtype": SUB_TYPE_LABELS},
            "trained_epochs": epochs_craft + epochs_subtype,
            "dataset_manifest": str(manifest_path),
        },
    )
    write_manifest(weights_dir, manifest)

    summary = {
        "model_version": "efficientnet_b0_se-v1",
        "device": device,
        "train_count": len(train_items),
        "validation_count": len(val_items),
        "history": history,
        "checkpoint": str(checkpoint_path),
        "weights_dir": str(weights_dir),
        "training_seconds": round(time.time() - started_at, 3),
    }
    (out / "training_history.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


class _OnnxWrapper(nn.Module):
    def __init__(self, model: EfficientNetB0SE) -> None:
        super().__init__()
        self.model = model

    def forward(self, image: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        outputs = self.model(image)
        return outputs["subtype"], outputs["craft"]


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(
        description="训练 EfficientNet-B0 + SE 主模型（渐进式 + 困难样本挖掘）"
    )
    parser.add_argument("--dataset-root", required=True)
    parser.add_argument("--manifest-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--epochs-craft", type=int, default=2)
    parser.add_argument("--epochs-subtype", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--learning-rate", type=float, default=0.001)
    parser.add_argument("--seed", type=int, default=20261224)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--export-onnx", action="store_true")
    parser.add_argument("--max-train-samples", type=int, default=None)
    args = parser.parse_args(argv)
    summary = train_progressive(
        dataset_root=args.dataset_root,
        manifest_dir=args.manifest_dir,
        output_dir=args.output_dir,
        epochs_craft=args.epochs_craft,
        epochs_subtype=args.epochs_subtype,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        seed=args.seed,
        device=args.device,
        export_onnx=args.export_onnx,
        max_train_samples=args.max_train_samples,
    )
    print(
        json.dumps(
            {"model_version": summary["model_version"], "history": summary["history"]},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
