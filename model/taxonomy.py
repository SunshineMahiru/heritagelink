"""工艺分类字典（与后端 ``app.schemas.works`` 及《工艺分类体系定义》保持一致）。

模型只识别 P0 的 4 个子类与对应风格标签；任何字典变更必须先改设计文档与后端枚举，
再同步本文件（`model/tests/test_taxonomy.py` 校验与后端枚举一致）。
"""

from __future__ import annotations

CRAFT_TYPES: tuple[str, ...] = ("ceramic", "embroidery")

CRAFT_SUB_TYPES: dict[str, tuple[str, ...]] = {
    "ceramic": ("blue_and_white", "famille_rose"),
    "embroidery": ("su_xiu", "xiang_xiu"),
}

STYLE_TAGS: dict[str, tuple[str, ...]] = {
    "ceramic": (
        "traditional_pattern",
        "modern_minimalist",
        "antique_replica",
        "artistic_innovation",
        "functional_ware",
    ),
    "embroidery": (
        "realistic_delicate",
        "freehand_abstract",
        "traditional_theme",
        "modern_theme",
        "double_sided",
    ),
}

# 子类 → 所属工艺大类
SUB_TYPE_TO_CRAFT: dict[str, str] = {
    sub_type: craft_type
    for craft_type, sub_types in CRAFT_SUB_TYPES.items()
    for sub_type in sub_types
}

# 按唯一顺序排列的标签表：训练标签映射与推理输出共用
CRAFT_LABELS: dict[str, int] = {
    craft_type: index for index, craft_type in enumerate(CRAFT_TYPES)
}
SUB_TYPE_LABELS: dict[str, int] = {
    sub_type: index
    for index, sub_type in enumerate(
        [
            sub_type
            for craft_type in CRAFT_TYPES
            for sub_type in CRAFT_SUB_TYPES[craft_type]
        ]
    )
}
SUB_TYPE_LABEL_NAMES: tuple[str, ...] = tuple(SUB_TYPE_LABELS)

SUB_TYPE_PREFIX = "craft_subtype:"
IMAGE_MEAN: tuple[float, float, float] = (0.485, 0.456, 0.406)
IMAGE_STD: tuple[float, float, float] = (0.229, 0.224, 0.225)
IMAGE_SIZE = 224


def validate_craft_sub_type(craft_type: str, sub_type: str) -> None:
    """校验工艺大类与子类归属；不合法时抛出 ``ValueError``。"""

    if craft_type not in CRAFT_SUB_TYPES:
        raise ValueError(f"未知工艺大类：{craft_type}")
    if sub_type not in CRAFT_SUB_TYPES[craft_type]:
        raise ValueError(f"子类 {sub_type} 不属于工艺 {craft_type}")


def validate_style_tags(craft_type: str, style_tags: list[str]) -> None:
    if craft_type not in STYLE_TAGS:
        raise ValueError(f"未知工艺大类：{craft_type}")
    unknown = [tag for tag in style_tags if tag not in STYLE_TAGS[craft_type]]
    if unknown:
        raise ValueError(f"风格标签不属于工艺 {craft_type}：{unknown}")
