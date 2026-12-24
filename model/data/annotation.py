"""标注文件校验与双人一致率（P2-08）。

- 标注字段：样本 ID、工艺大类、子类、风格标签、标注人；
- 一致率口径：两人对同一子类的标注一致条数占比（目标 ≥90%），同时给出 Cohen's kappa；
- 仅报告真实计算值，不预填一致率；分歧样本输出仲裁清单。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from model.taxonomy import CRAFT_TYPES, validate_craft_sub_type, validate_style_tags

AGREEMENT_THRESHOLD = 0.90


@dataclass(frozen=True)
class Annotation:
    sample_id: str
    craft_type: str
    sub_type: str
    annotator: str
    style_tags: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Annotation:
        if not isinstance(raw, dict):
            raise ValueError("标注记录必须为对象")
        missing = [
            key
            for key in ("sample_id", "craft_type", "sub_type", "annotator")
            if not raw.get(key)
        ]
        if missing:
            raise ValueError(f"标注记录缺少字段：{missing}")
        craft_type = str(raw["craft_type"])
        if craft_type not in CRAFT_TYPES:
            raise ValueError(f"工艺大类不合法：{craft_type}")
        sub_type = str(raw["sub_type"])
        validate_craft_sub_type(craft_type, sub_type)
        style_tags = raw.get("style_tags") or []
        if not isinstance(style_tags, list) or not all(
            isinstance(tag, str) for tag in style_tags
        ):
            raise ValueError("style_tags 必须为字符串列表")
        validate_style_tags(craft_type, style_tags)
        return cls(
            sample_id=str(raw["sample_id"]),
            craft_type=craft_type,
            sub_type=sub_type,
            annotator=str(raw["annotator"]),
            style_tags=list(dict.fromkeys(style_tags)),
        )


def cohen_kappa(labels_a: list[str], labels_b: list[str]) -> float:
    if len(labels_a) != len(labels_b):
        raise ValueError("两组标签数量不一致")
    if not labels_a:
        raise ValueError("标签不能为空")
    total = len(labels_a)
    observed = (
        sum(1 for left, right in zip(labels_a, labels_b, strict=False) if left == right)
        / total
    )
    labels = sorted(set(labels_a) | set(labels_b))
    expected = 0.0
    for label in labels:
        expected += (labels_a.count(label) / total) * (labels_b.count(label) / total)
    if expected >= 1.0:
        return 1.0 if observed >= 1.0 else 0.0
    return round((observed - expected) / (1 - expected), 4)


def agreement_report(
    annotations_a: Iterable[Annotation],
    annotations_b: Iterable[Annotation],
    *,
    field: str = "sub_type",
    threshold: float = AGREEMENT_THRESHOLD,
) -> dict[str, Any]:
    """按样本 ID 对齐两位标注者，返回一致率、kappa 与分歧清单。"""

    if field not in {"craft_type", "sub_type"}:
        raise ValueError("仅支持比较 craft_type 或 sub_type")
    list_a = list(annotations_a)
    list_b = list(annotations_b)
    first = {item.sample_id: item for item in list_a}
    second = {item.sample_id: item for item in list_b}
    if len(first) != len(list_a) or len(second) != len(list_b):
        raise ValueError("同一标注者存在重复样本 ID")
    if not first or set(first) != set(second):
        raise ValueError("两位标注者的样本集合不一致或为空")
    sample_ids = sorted(first)
    labels_a = [getattr(first[sample_id], field) for sample_id in sample_ids]
    labels_b = [getattr(second[sample_id], field) for sample_id in sample_ids]
    agreed = sum(
        1 for left, right in zip(labels_a, labels_b, strict=False) if left == right
    )
    rate = round(agreed / len(sample_ids), 4)
    disagreements = [
        {
            "sample_id": sample_id,
            "annotator_a": getattr(first[sample_id], field),
            "annotator_b": getattr(second[sample_id], field),
        }
        for sample_id in sample_ids
        if getattr(first[sample_id], field) != getattr(second[sample_id], field)
    ]
    return {
        "field": field,
        "sample_count": len(sample_ids),
        "agreed_count": agreed,
        "agreement_rate": rate,
        "cohen_kappa": cohen_kappa(labels_a, labels_b),
        "threshold": threshold,
        "meets_threshold": rate >= threshold,
        "disagreements": disagreements,
    }
