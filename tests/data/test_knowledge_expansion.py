"""知识库扩充包（2026-12-28，50 篇）离线一致性测试（B-DT-10 / 90+ P0-5）。"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DIR = REPO / "data/knowledge/expansion_2026-12-28"
MANIFEST = DIR / "manifest_expansion_2026-12-28.json"
CHUNKS = DIR / "chunks_manifest_expansion_2026-12-28.json"
OLD_MANIFEST = REPO / "data/knowledge/manifest.json"
DOCS_PROCESSED = REPO / "data/processed/knowledge_docs_expansion_2026-12-28.jsonl"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_manifest_counts_and_targets() -> None:
    manifest = _load(MANIFEST)
    assert manifest["total_docs"] == 50
    assert manifest["by_sub_type"] == {
        "blue_and_white": 14,
        "famille_rose": 13,
        "su_xiu": 12,
        "xiang_xiu": 11,
    }
    assert all(count >= 8 for count in manifest["by_sub_type"].values())
    assert manifest["by_craft_type"] == {"ceramic": 27, "embroidery": 23}
    assert manifest["sub_type_completeness"] == 1.0
    assert manifest["existing_docs_before"] == 31
    assert manifest["expected_total_after_import"] == 81 >= 80
    old = _load(OLD_MANIFEST)
    assert old["total_docs"] == 31


def test_docs_metadata_complete_and_sources_traceable() -> None:
    manifest = _load(MANIFEST)
    docs = manifest["docs"]
    assert len(docs) == 50
    assert len({doc["doc_id"] for doc in docs}) == 50
    assert all(doc["sub_type"] for doc in docs)
    assert all(doc["title"] and doc["source_url"].startswith("http") for doc in docs)
    assert all(doc["content_sha256"] and doc["char_count"] >= 500 for doc in docs)
    assert all(doc["license"] for doc in docs)
    by_sub = Counter(doc["sub_type"] for doc in docs)
    assert by_sub == Counter(manifest["by_sub_type"])
    # 不混入非目标子类或其他工艺
    assert {doc["craft_type"] for doc in docs} == {"ceramic", "embroidery"}


def test_chunks_manifest_consistent() -> None:
    chunks = _load(CHUNKS)
    assert chunks["document_count"] == 50
    assert chunks["indexed_document_count"] == 50
    assert chunks["chunk_count"] == 250
    assert chunks["skipped"] == []
    assert chunks["chunks_by_craft_type"] == {"ceramic": 108, "embroidery": 142}
    assert chunks["chunking"]["chunk_size"] == 400


def test_collector_script_reproducible_contract() -> None:
    script = (REPO / "data/scripts/collect_knowledge_expansion_2026-12-28.py").read_text(encoding="utf-8")
    assert "openaccess-api.clevelandart.org" in script
    assert "sub_type_completeness" in script
    assert ">= 8" in script or "< 8" in script


def test_processed_docs_content_if_present() -> None:
    """本地存在正文时校验内容与 manifest 哈希一致（干净克隆无 processed 时跳过）。"""

    if not DOCS_PROCESSED.is_file():
        pytest.skip("data/processed 正文不入 Git，干净克隆跳过正文校验")
    import hashlib

    rows = [json.loads(line) for line in DOCS_PROCESSED.read_text(encoding="utf-8").splitlines() if line.strip()]
    manifest = _load(MANIFEST)
    assert len(rows) == 50
    by_id = {row["doc_id"]: row for row in rows}
    for meta in manifest["docs"]:
        row = by_id[meta["doc_id"]]
        assert hashlib.sha256(row["content"].encode("utf-8")).hexdigest() == meta["content_sha256"]
        assert len(row["content"]) == meta["char_count"]
