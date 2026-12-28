"""2026-12-28 数据集发布包（v3：40 张排除 + 目视复核补足 + 演示白名单）一致性测试。"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from model.taxonomy import validate_style_tags

REPO = Path(__file__).resolve().parents[2]
REL = REPO / "data/releases/2026-12-28"
V2 = REPO / "data/releases/2026-12-26"


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _csv(path: Path) -> list[dict]:
    return list(csv.DictReader(path.open(encoding="utf-8")))


def test_v3_manifest_and_splits() -> None:
    manifest = json.loads((REL / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dataset_version"] == "dataset-2026-12-28"
    assert manifest["total_kept"] == 550
    assert manifest["by_sub_type"] == {
        "blue_and_white": 150,
        "famille_rose": 150,
        "su_xiu": 150,
        "xiang_xiu": 100,
    }
    assert manifest["origin_counts"] == {"met_open_access": 121, "web_search": 429}
    splits = manifest["splits"]
    assert splits["train"]["total"] == 388
    assert splits["validation"]["total"] == 81
    assert splits["test"]["total"] == 81
    ids = []
    for name in ("train", "validation", "test"):
        rows = _jsonl(REL / f"{name}.jsonl")
        ids.append({r["sample_id"] for r in rows})
        assert len(rows) == len(ids[-1])
    assert not (ids[0] & ids[1]) and not (ids[0] & ids[2]) and not (ids[1] & ids[2])

    ann_ids = {a["sample_id"] for a in _jsonl(REL / "annotations.jsonl")}
    assert ann_ids == ids[0] | ids[1] | ids[2]


def test_exclusion_list_40_and_disjoint() -> None:
    excluded = _csv(REL / "exclusion_list_2026-12-28.csv")
    assert len(excluded) == 40
    ex_ids = {r["sample_id"] for r in excluded}
    assert len(ex_ids) == 40
    assert Counter(r["reason_category"] for r in excluded) == {
        "met_boundary_non_pure_blue_and_white": 30,
        "met_mislabel_metal_object": 1,
        "imitation_or_material_unverifiable": 7,
        "weak_source_evidence": 1,
        "suspect_mislabel_su_xiu": 1,
    }
    v2_ann = {a["sample_id"] for a in _jsonl(V2 / "annotations.jsonl")}
    ann_ids = {a["sample_id"] for a in _jsonl(REL / "annotations.jsonl")}
    assert ex_ids <= v2_ann, "排除清单必须全部来自 v2 发布包"
    assert not (ann_ids & ex_ids), "v3 三划分与排除清单交集必须为 0"
    # 39 个已裁决问题样本 + 3b965e1bd82d 均在清单内
    for sid in (
        "ceramic-blue_and_white-53775",
        "ceramic-blue_and_white-46318",
        "embroidery-xiang_xiu-fef145103a8a",
        "embroidery-su_xiu-4980eb413d08",
        "embroidery-xiang_xiu-c6c9ff213107",
        "embroidery-xiang_xiu-3b965e1bd82d",
    ):
        assert sid in ex_ids
    # v2 中 4 条 test 脏标签全部不在 v3 测试集
    v2_test = {r["sample_id"] for r in _jsonl(V2 / "test.jsonl")}
    assert len(v2_test & ex_ids) == 4
    v3_test = {r["sample_id"] for r in _jsonl(REL / "test.jsonl")}
    assert not (v3_test & ex_ids)


def test_refill_review_records_and_style_tags() -> None:
    refill = _csv(REL / "refill_review_2026-12-28.csv")
    assert len(refill) == 40
    assert {r["sample_id"] for r in refill} == {
        r["sample_id"] for r in refill if r["review_result"] == "accepted_visual_review"
    }
    assert Counter(r["sub_type"] for r in refill) == {
        "blue_and_white": 31,
        "su_xiu": 3,
        "xiang_xiu": 6,
    }
    assert all(r["reviewer"] == "成员B" and r["reviewed_at"] == "2026-12-28" and r["visual_note"] for r in refill)
    ann = {a["sample_id"]: a for a in _jsonl(REL / "annotations.jsonl")}
    for row in refill:
        assert row["sample_id"] in ann
        assert ann[row["sample_id"]]["sub_type_review"] == "v3_visual_refill_2026_12_28"


def test_style_tags_complete_and_valid() -> None:
    ann = _jsonl(REL / "annotations.jsonl")
    for a in ann:
        assert a["style_tags"], a["sample_id"]
        assert len(a["style_tags"]) == len(set(a["style_tags"]))
        validate_style_tags(a["craft_type"], a["style_tags"])
    style_csv = _csv(REL / "style_tags_2026-12-28.csv")
    assert len(style_csv) == 550
    assert {r["sample_id"] for r in style_csv} == {a["sample_id"] for a in ann}


def test_demo_cc0_whitelist_121() -> None:
    rows = _csv(REL / "demo_cc0_whitelist_2026-12-28.csv")
    assert len(rows) == 121
    assert Counter(r["sub_type"] for r in rows) == {"blue_and_white": 82, "famille_rose": 39}
    assert all("CC0" in r["license"] for r in rows)
    assert all(r["met_object_url"].startswith("https://www.metmuseum.org/art/collection/search/") for r in rows)
    excluded = {r["sample_id"] for r in _csv(REL / "exclusion_list_2026-12-28.csv")}
    assert not ({r["sample_id"] for r in rows} & excluded)
    # 121 全部是 v3 中保留的 Met 样本
    ann = {a["sample_id"]: a for a in _jsonl(REL / "annotations.jsonl")}
    for row in rows:
        assert ann[row["sample_id"]]["origin"] == "met_open_access"


def test_provenance_checksums_and_lf() -> None:
    prov = _csv(REL / "label_provenance.csv")
    ann = _jsonl(REL / "annotations.jsonl")
    assert len(prov) == 550
    assert {p["sample_id"] for p in prov} == {a["sample_id"] for a in ann}
    sums = {}
    for line in (REL / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        sums[name] = digest
    for path in sorted(REL.iterdir()):
        if path.is_file() and path.name != "SHA256SUMS":
            assert sums[path.name] == hashlib.sha256(path.read_bytes()).hexdigest(), path.name
    for path in sorted(REL.iterdir()):
        if path.is_file() and path.suffix in {".json", ".jsonl", ".csv", ".md"}:
            raw = path.read_bytes()
            assert b"\r\n" not in raw, path.name
            assert raw.endswith(b"\n"), path.name


@pytest.mark.parametrize(
    ("text", "forbidden"),
    [
        ("data/releases/2026-12-26/README.md", "陶瓷（302）"),
        ("data/releases/2026-12-26/README.md", "刺绣（248）"),
    ],
)
def test_v2_readme_corrected_counts(text: str, forbidden: str) -> None:
    assert forbidden not in (REPO / text).read_text(encoding="utf-8")
