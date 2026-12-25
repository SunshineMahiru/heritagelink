"""2026-12-25 数据集发布包一致性测试（P2-02/P2-03/P2-06~P2-10）。"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
REL = REPO / "data/releases/2026-12-25"


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_release_manifest_targets() -> None:
    manifest = json.loads((REL / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["total_kept"] == 550
    assert manifest["by_sub_type"] == {
        "blue_and_white": 150,
        "famille_rose": 150,
        "su_xiu": 150,
        "xiang_xiu": 100,
    }
    splits = manifest["splits"]
    assert splits["train"]["total"] + splits["validation"]["total"] + splits["test"]["total"] == 550
    assert splits["train"]["total"] == 388
    assert splits["validation"]["total"] == 81
    assert splits["test"]["total"] == 81


def test_splits_disjoint_and_labeled() -> None:
    ids = {}
    for name in ("train", "validation", "test"):
        rows = _jsonl(REL / f"{name}.jsonl")
        ids[name] = {r["sample_id"] for r in rows}
        assert len(ids[name]) == len(rows)
        for r in rows:
            assert r["sub_type"] in {"blue_and_white", "famille_rose", "su_xiu", "xiang_xiu"}
            assert r["dhash"]
    assert not (ids["train"] & ids["validation"])
    assert not (ids["train"] & ids["test"])
    assert not (ids["validation"] & ids["test"])


def test_provenance_covers_release() -> None:
    ann = _jsonl(REL / "annotations.jsonl")
    prov = list(csv.DictReader((REL / "label_provenance.csv").open(encoding="utf-8")))
    assert len(ann) == len(prov) == 550
    assert {a["sample_id"] for a in ann} == {p["sample_id"] for p in prov}
    assert all(p["source_url"] for p in prov)
    origins = Counter(p["origin_detail"] for p in prov)
    assert origins["Met Open Access 2026-12-24 采集"] == 152
    assert sum(v for k, v in origins.items() if k != "Met Open Access 2026-12-24 采集") == 398


def test_review_and_calibration_material() -> None:
    review_path = REPO / "data/met_open_access/manual_review_result_2026-12-25.csv"
    rows = list(csv.DictReader(review_path.open(encoding="utf-8")))
    assert len({r["object_id"] for r in rows}) == 173  # 175 行含 1 个对象重复出现在两个候选池
    assert all(r["review_result"] and r["reviewer"] and r["reviewed_at"] == "2026-12-25" for r in rows)
    calib = list(csv.DictReader((REL / "calibration_20.csv").open(encoding="utf-8")))
    assert len(calib) == 20
    assert sum(1 for c in calib if c["agree"] == "yes") == 20
    agreement = json.loads((REL / "agreement_report.json").read_text(encoding="utf-8"))
    assert agreement["n"] == 20 and agreement["agreement_rate"] == 1.0
    augment = json.loads((REL / "augment_summary.json").read_text(encoding="utf-8"))
    assert augment["train_total"] == augment["augmented_count"] == 388
