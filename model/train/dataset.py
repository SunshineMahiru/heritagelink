"""PyTorch 数据集封装：读取流水线清单，训练集应用增强，验证/测试集使用确定性预处理。"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.utils.data import Dataset

from ..data.augment import augment_image
from ..taxonomy import CRAFT_LABELS, STYLE_TAGS, SUB_TYPE_LABELS
from ..utils.image import load_rgb, preprocess_image


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def style_label_indices(craft_type: str, style_tags: list[str]) -> list[int]:
    """把工艺对应的风格标签映射到全局 10 维多标签索引。"""

    mapping = {
        tag: index
        for index, (craft, tag) in enumerate(_style_pairs())
        if craft == craft_type
    }
    return sorted(mapping[tag] for tag in style_tags if tag in mapping)


def _style_pairs() -> list[tuple[str, str]]:
    return [(craft, tag) for craft, tags in STYLE_TAGS.items() for tag in tags]


class WorkImageDataset(Dataset):
    def __init__(
        self,
        items: list[dict[str, Any]],
        dataset_root: str | Path,
        *,
        train: bool = False,
        seed: int = 20261224,
    ) -> None:
        self.items = items
        self.root = Path(dataset_root)
        self.train = train
        self.seed = seed
        self.epoch = 0

    def __len__(self) -> int:
        return len(self.items)

    def set_epoch(self, epoch: int) -> None:
        self.epoch = epoch

    def __getitem__(self, index: int) -> dict[str, Any]:
        item = self.items[index]
        image = load_rgb(self.root / item["image"])
        if self.train:
            rng = random.Random(self.seed + self.epoch * 100003 + index)
            image = augment_image(image, rng)
        tensor = torch.from_numpy(preprocess_image(image)).float()
        craft_type = str(item["craft_type"])
        sub_type = str(item["sub_type"])
        style_vector = torch.zeros(len(_style_pairs()), dtype=torch.float32)
        for style_index in style_label_indices(
            craft_type, list(item.get("style_tags") or [])
        ):
            style_vector[style_index] = 1.0
        return {
            "image": tensor,
            "craft": torch.tensor(CRAFT_LABELS[craft_type], dtype=torch.long),
            "subtype": torch.tensor(SUB_TYPE_LABELS[sub_type], dtype=torch.long),
            "style": style_vector,
            "sample_id": item["sample_id"],
        }


def class_weights_from_items(
    items: list[dict[str, Any]], label_key: str, labels: dict[str, int]
) -> np.ndarray:
    """按类别频次倒数为权重（困难样本挖掘阶段再按损失加权）。"""

    counts = {label: 0 for label in labels}
    for item in items:
        counts[str(item[label_key])] += 1
    total = max(1, len(items))
    weights = []
    for label in sorted(labels, key=lambda name: labels[name]):
        count = counts.get(label, 0)
        weights.append(total / (len(labels) * count) if count else 0.0)
    return np.asarray(weights, dtype=np.float32)
