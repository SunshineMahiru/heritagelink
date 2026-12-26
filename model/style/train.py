"""风格投影层训练（P2-16）：ViT 编码器 + 512 维投影，使用数据集清单的风格多标签监督训练。

- 目标：按清单样本的 ``style_tags`` 构造 10 维风格多标签目标（对应工艺的 5 个风格标签）；
- 训练完成后仅保存编码器（ViT + 512 维投影）到 ``vit_style.pt``，并写入 ``style_meta.json``
  （``trained=true``、``projection_trained=true``）与权重清单 ``manifest.json``（SHA-256）；
- 权重与训练产物不提交 Git；显存/算力不足时可在 CPU 上运行小规模训练/冒烟。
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
from torch.utils.data import DataLoader

from model.style.extract import (
    STYLE_BACKBONE_NAME,
    STYLE_EMBEDDING_DIM,
    STYLE_IMAGE_SIZE,
    STYLE_MODEL_NAME,
    STYLE_PATCH_SIZE,
    STYLE_VECTOR_DIM,
    build_vit_style_encoder,
)
from model.taxonomy import STYLE_TAGS
from model.train.dataset import WorkImageDataset, read_jsonl
from model.utils.weights import build_manifest, write_manifest

STYLE_MODEL_VERSION = "vit-b16-style-v2"


def _set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def _style_pairs() -> list[tuple[str, str]]:
    return [(craft, tag) for craft, tags in STYLE_TAGS.items() for tag in tags]


def train_style_projection(
    *,
    dataset_root: str | Path,
    manifest_dir: str | Path,
    output_dir: str | Path,
    epochs: int = 3,
    batch_size: int = 8,
    learning_rate: float = 0.001,
    seed: int = 20261224,
    device: str = "cpu",
    max_train_samples: int | None = None,
    pretrained: bool = False,
) -> dict[str, Any]:
    """训练 ViT 风格编码器与 512 维投影层；返回训练摘要并写出权重、元数据与清单。"""

    started_at = time.time()
    _set_seed(seed)
    root = Path(dataset_root)
    manifest_path = Path(manifest_dir)
    out = Path(output_dir)
    train_items = read_jsonl(manifest_path / "train.jsonl")
    if max_train_samples is not None:
        train_items = train_items[:max_train_samples]
    if not train_items:
        raise ValueError("训练集样本不足，无法训练风格投影层")

    torch_device = torch.device(device)
    dataset = WorkImageDataset(train_items, root, train=True, seed=seed)
    loader = DataLoader(dataset, batch_size=batch_size, shuffle=True, num_workers=0)

    encoder = build_vit_style_encoder(pretrained=pretrained).to(torch_device)
    style_pairs = _style_pairs()
    classifier = nn.Linear(STYLE_VECTOR_DIM, len(style_pairs)).to(torch_device)
    optimizer = torch.optim.AdamW(
        list(encoder.parameters()) + list(classifier.parameters()), lr=learning_rate
    )
    loss_fn = nn.functional.binary_cross_entropy_with_logits

    history: list[dict[str, Any]] = []
    for epoch in range(1, epochs + 1):
        dataset.set_epoch(epoch)
        encoder.train()
        classifier.train()
        losses: list[float] = []
        for batch in loader:
            images = batch["image"].to(torch_device)
            style_targets = batch["style"].to(torch_device)
            optimizer.zero_grad()
            embeddings = encoder(images)
            logits = classifier(embeddings)
            loss = loss_fn(logits, style_targets)
            loss.backward()
            optimizer.step()
            losses.append(float(loss.detach()))
        history.append(
            {
                "epoch": epoch,
                "train_loss": round(float(np.mean(losses)), 6),
                "train_count": len(train_items),
            }
        )

    encoder.eval()
    weights_dir = out / "weights"
    weights_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = weights_dir / "vit_style.pt"
    torch.save(encoder.state_dict(), checkpoint_path)
    meta = {
        "model_name": STYLE_MODEL_NAME,
        "model_version": STYLE_MODEL_VERSION,
        "architecture": "vit_b_16_style_projection",
        "backbone": f"torchvision.{STYLE_BACKBONE_NAME}",
        "pretrained": pretrained,
        "trained": True,
        "projection_trained": True,
        "image_size": STYLE_IMAGE_SIZE,
        "patch_size": STYLE_PATCH_SIZE,
        "embedding_dim": STYLE_EMBEDDING_DIM,
        "positional_encoding": "encoder.pos_embedding",
        "style_vector_dim": STYLE_VECTOR_DIM,
        "style_labels": {craft: list(tags) for craft, tags in STYLE_TAGS.items()},
        "trained_epochs": epochs,
        "train_count": len(train_items),
        "trained_on": str(manifest_path),
    }
    (weights_dir / "style_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    manifest = build_manifest(
        weights_dir,
        model_version=STYLE_MODEL_VERSION,
        extra={
            "model_type": "vit_style_projection",
            "architecture": "vit_b_16_style_projection",
            "pretrained": pretrained,
            "projection_trained": True,
            "labels": {"style": meta["style_labels"]},
            "trained_epochs": epochs,
            "dataset_manifest": str(manifest_path),
        },
    )
    write_manifest(weights_dir, manifest)

    summary = {
        "model_version": STYLE_MODEL_VERSION,
        "device": device,
        "train_count": len(train_items),
        "history": history,
        "checkpoint": str(checkpoint_path),
        "weights_dir": str(weights_dir),
        "training_seconds": round(time.time() - started_at, 3),
    }
    (out / "style_training_history.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(
        description="训练 ViT 风格编码器与 512 维投影层（P2-16）"
    )
    parser.add_argument("--dataset-root", required=True)
    parser.add_argument("--manifest-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--learning-rate", type=float, default=0.001)
    parser.add_argument("--seed", type=int, default=20261224)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--max-train-samples", type=int, default=None)
    parser.add_argument(
        "--pretrained",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="默认加载 ImageNet 预训练 ViT-B/16 骨干后训练投影层；--no-pretrained 仅用于冒烟调节",
    )
    args = parser.parse_args(argv)
    summary = train_style_projection(
        dataset_root=args.dataset_root,
        manifest_dir=args.manifest_dir,
        output_dir=args.output_dir,
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        seed=args.seed,
        device=args.device,
        max_train_samples=args.max_train_samples,
        pretrained=args.pretrained,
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
