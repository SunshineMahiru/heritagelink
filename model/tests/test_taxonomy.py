"""工艺分类字典与后端枚举一致性测试。"""

from __future__ import annotations

import pytest

from app.schemas.works import CRAFT_SUB_TYPES as BACKEND_SUB_TYPES
from app.schemas.works import STYLE_TAGS as BACKEND_STYLE_TAGS
from model.taxonomy import (
    CRAFT_LABELS,
    CRAFT_SUB_TYPES,
    STYLE_TAGS,
    SUB_TYPE_LABELS,
    SUB_TYPE_TO_CRAFT,
    validate_craft_sub_type,
    validate_style_tags,
)


def test_taxonomy_matches_backend_enums() -> None:
    assert set(CRAFT_SUB_TYPES) == set(BACKEND_SUB_TYPES)
    for craft, sub_types in CRAFT_SUB_TYPES.items():
        assert set(sub_types) == set(BACKEND_SUB_TYPES[craft])
    assert set(STYLE_TAGS) == set(BACKEND_STYLE_TAGS)
    for craft, tags in STYLE_TAGS.items():
        assert set(tags) == set(BACKEND_STYLE_TAGS[craft])


def test_label_maps_are_unique_and_consistent() -> None:
    assert len(CRAFT_LABELS) == 2 and len(set(CRAFT_LABELS.values())) == 2
    assert len(SUB_TYPE_LABELS) == 4 and len(set(SUB_TYPE_LABELS.values())) == 4
    for craft, sub_types in CRAFT_SUB_TYPES.items():
        for sub_type in sub_types:
            assert SUB_TYPE_TO_CRAFT[sub_type] == craft
    assert SUB_TYPE_TO_CRAFT == {
        sub_type: craft
        for craft, sub_types in CRAFT_SUB_TYPES.items()
        for sub_type in sub_types
    }


def test_validate_helpers_reject_invalid_values() -> None:
    validate_craft_sub_type("ceramic", "blue_and_white")
    with pytest.raises(ValueError):
        validate_craft_sub_type("jade", "blue_and_white")
    with pytest.raises(ValueError):
        validate_craft_sub_type("ceramic", "su_xiu")
    validate_style_tags("ceramic", ["traditional_pattern"])
    with pytest.raises(ValueError):
        validate_style_tags("embroidery", ["traditional_pattern"])
