"""2026-12-26 数据集发布包（网页标签人工清洗 + 风格标签）一致性测试。"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

from model.taxonomy import validate_style_tags

REPO = Path(__file__).resolve().parents[2]
REL = REPO / "data/releases/2026-12-26"
OLD = REPO / "data/releases/2026-12-25"


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_v2_manifest_and_splits() -> None:
    manifest = json.loads((REL / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["dataset_version"] == "dataset-2026-12-26"
    assert manifest["total_kept"] == 550
    assert manifest["by_sub_type"] == {
        "blue_and_white": 150,
        "famille_rose": 150,
        "su_xiu": 150,
        "xiang_xiu": 100,
    }
    assert manifest["origin_counts"] == {"met_open_access": 152, "web_search": 398}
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


def test_web_review_counts_and_effect() -> None:
    review = list(csv.DictReader((REL / "web_label_review_2026-12-26.csv").open(encoding="utf-8")))
    decisions = Counter(r["decision"] for r in review)
    assert decisions["keep"] + decisions["reject"] == 398
    assert decisions["backfill_accept"] == 93
    rejected = {r["sample_id"] for r in review if r["decision"] == "reject"}
    backfill = {r["sample_id"] for r in review if r["decision"] == "backfill_accept"}
    assert len(rejected) == 93 and not (rejected & backfill)
    assert all(r["reason"] for r in review if r["decision"] != "keep")

    ann = _jsonl(REL / "annotations.jsonl")
    ann_ids = {a["sample_id"] for a in ann}
    assert len(ann) == 550
    assert not (ann_ids & rejected)
    assert backfill <= ann_ids
    web = [a for a in ann if a["origin"] == "web_search"]
    assert len(web) == 398
    assert all(a.get("sub_type_review") for a in web)
    # 原 398 张网页样本中保留的张数 = 305，补足 93 张后仍为 398
    kept_original = {a["sample_id"] for a in web} & {a["sample_id"] for a in _jsonl(OLD / "annotations.jsonl")}
    assert len(kept_original) == 305


def test_met_unchanged_between_releases() -> None:
    old_met = {
        a["sample_id"]: a["sub_type"] for a in _jsonl(OLD / "annotations.jsonl") if a["origin"] == "met_open_access"
    }
    new_met = {
        a["sample_id"]: a["sub_type"] for a in _jsonl(REL / "annotations.jsonl") if a["origin"] == "met_open_access"
    }
    assert old_met == new_met and len(new_met) == 152


def test_style_tags_complete_and_valid() -> None:
    ann = _jsonl(REL / "annotations.jsonl")
    for a in ann:
        assert a["style_tags"], a["sample_id"]
        assert len(a["style_tags"]) == len(set(a["style_tags"]))
        validate_style_tags(a["craft_type"], a["style_tags"])
    style_csv = list(csv.DictReader((REL / "style_tags_2026-12-26.csv").open(encoding="utf-8")))
    assert len(style_csv) == 550
    assert {r["sample_id"] for r in style_csv} == {a["sample_id"] for a in ann}
    for name in ("train", "validation", "test"):
        assert all(r["style_tags"] for r in _jsonl(REL / f"{name}.jsonl"))


def test_provenance_and_checksums_cover_release() -> None:
    import hashlib

    prov = list(csv.DictReader((REL / "label_provenance.csv").open(encoding="utf-8")))
    ann = _jsonl(REL / "annotations.jsonl")
    assert len(prov) == 550
    assert {p["sample_id"] for p in prov} == {a["sample_id"] for a in ann}
    sums = {}
    for line in (REL / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        sums[name] = digest
    for name in (
        "annotations.jsonl",
        "train.jsonl",
        "validation.jsonl",
        "test.jsonl",
        "manifest.json",
        "label_provenance.csv",
        "web_label_review_2026-12-26.csv",
        "style_tags_2026-12-26.csv",
    ):
        assert sums[name] == hashlib.sha256((REL / name).read_bytes()).hexdigest()


def test_release_text_files_are_lf() -> None:
    """仓库 .gitattributes 固定 LF：检出后文本清单不得含 CRLF，保证 SHA256SUMS 跨平台一致。"""
    for name in (
        "annotations.jsonl",
        "train.jsonl",
        "validation.jsonl",
        "test.jsonl",
        "manifest.json",
        "label_provenance.csv",
        "web_label_review_2026-12-26.csv",
        "style_tags_2026-12-26.csv",
        "SHA256SUMS",
    ):
        raw = (REL / name).read_bytes()
        assert b"\r\n" not in raw, name
        assert raw.endswith(b"\n"), name
