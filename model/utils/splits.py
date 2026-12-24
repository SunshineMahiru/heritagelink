"""数据集划分（P2-09）：按子类分层 70/15/15，测试集仅供最终评估。"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterable
from typing import Any


def stratified_split(
    items: Iterable[dict[str, Any]],
    *,
    label_key: str = "sub_type",
    ratios: tuple[float, float, float] = (0.7, 0.15, 0.15),
    seed: int = 20261214,
) -> dict[str, list[dict[str, Any]]]:
    """按标签分层划分；每个标签至少保留 1 条到各划分（样本数 ≥3 时）。"""

    if (
        len(ratios) != 3
        or abs(sum(ratios) - 1.0) > 1e-6
        or any(value <= 0 for value in ratios)
    ):
        raise ValueError("划分比例须为三个正数且合计为 1（train/val/test）")
    by_label: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        label = item.get(label_key)
        if not label:
            raise ValueError(f"样本缺少分层标签字段 {label_key}：{item}")
        by_label[str(label)].append(dict(item))

    rng = random.Random(seed)
    result: dict[str, list[dict[str, Any]]] = {
        "train": [],
        "validation": [],
        "test": [],
    }
    for label in sorted(by_label):
        group = sorted(by_label[label], key=lambda item: str(item.get("sample_id", "")))
        rng.shuffle(group)
        total = len(group)
        if total == 1:
            result["train"].extend(group)
            continue
        if total == 2:
            result["train"].append(group[0])
            result["validation"].append(group[1])
            continue
        n_validation = max(1, int(round(total * ratios[1])))
        n_test = max(1, int(round(total * ratios[2])))
        # 保证 train 至少占 1 条并随样本量缩放
        while n_validation + n_test >= total:
            if n_validation >= n_test and n_validation > 1:
                n_validation -= 1
            elif n_test > 1:
                n_test -= 1
            else:  # pragma: no cover - total ≥3 时必可满足
                break
        n_train = total - n_validation - n_test
        result["train"].extend(group[:n_train])
        result["validation"].extend(group[n_train : n_train + n_validation])
        result["test"].extend(group[n_train + n_validation :])
    for key in result:
        result[key].sort(key=lambda item: str(item.get("sample_id", "")))
    return result


def split_summary(
    splits: dict[str, list[dict[str, Any]]], *, label_key: str = "sub_type"
) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for name, items in splits.items():
        counts: dict[str, int] = defaultdict(int)
        for item in items:
            counts[str(item.get(label_key))] += 1
        summary[name] = {"total": len(items), "by_label": dict(sorted(counts.items()))}
    return summary
