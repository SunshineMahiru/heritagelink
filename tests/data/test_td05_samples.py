"""TD-05 低置信度样本正式分档清单一致性测试（主字段 confidence，API 口径）。"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TD = REPO / "docs/testing/evidence/TD-05-2026-12-26"
SRC = REPO / "docs/testing/evidence/v4-per-sample-predictions-2026-12-26"


def _rows() -> list[dict]:
    return list(csv.DictReader((TD / "td05_low_confidence_samples.csv").open(encoding="utf-8")))


def test_bin_counts_match_source_summary() -> None:
    rows = _rows()
    summary = json.loads((TD / "summary.json").read_text(encoding="utf-8"))
    src = json.loads((SRC / "summary.json").read_text(encoding="utf-8"))
    assert len(rows) == summary["total_low_confidence"] == 26
    for split in ("test", "validation"):
        split_rows = [r for r in rows if r["split"] == split]
        bins = Counter(r["bin"] for r in split_rows)
        ref = src["splits"][split]["api_conditional"]["confidence_bins"]
        assert bins["lt_0.6"] == ref["lt_0.6"]["count"]
        assert bins["0.6_to_0.8"] == ref["0.6_to_0.8"]["count"]
        for key in ("lt_0.6", "0.6_to_0.8"):
            assert [r["sample_id"] for r in split_rows if r["bin"] == key] == ref[key]["sample_ids"]
            assert summary["splits"][split]["bins"][key]["count"] == ref[key]["count"]
    mis = Counter((r["split"], r["bin"]) for r in rows if r["correct"] != "True")
    assert mis == {
        ("test", "lt_0.6"): 2,
        ("test", "0.6_to_0.8"): 5,
        ("validation", "lt_0.6"): 4,
        ("validation", "0.6_to_0.8"): 4,
    }


def test_confidence_thresholds_and_fields() -> None:
    for r in _rows():
        c = float(r["confidence"])
        assert 0.0 <= c < 0.8
        assert (r["bin"] == "lt_0.6") == (c < 0.6)
        assert r["correct"] == ("True" if r["predicted"] == r["true_sub_type"] else "False")
        assert r["predicted"] == r["joint_predicted"]
        assert r["sample_id"] and r["image"] and r["true_sub_type"] and r["true_craft"]


def test_samples_exist_in_release_and_source_hashes_match() -> None:
    ann = {
        json.loads(line)["sample_id"]
        for line in (REPO / "data/releases/2026-12-26/annotations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    assert {r["sample_id"] for r in _rows()} <= ann
    summary = json.loads((TD / "summary.json").read_text(encoding="utf-8"))
    assert summary["source"]["summary_sha256"] == hashlib.sha256((SRC / "summary.json").read_bytes()).hexdigest()
    for name, digest in summary["source"]["csv_sha256"].items():
        assert digest == hashlib.sha256((SRC / name).read_bytes()).hexdigest()
