"""青花分水技法专题短文增量包（2026-12-28 晚，3 篇）离线一致性测试。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DIR = REPO / "data/knowledge/supplement_fenshui_2026-12-28"
MANIFEST = DIR / "manifest_fenshui_2026-12-28.json"
CHUNKS = DIR / "chunks_manifest_fenshui_2026-12-28.json"
DOCS_PROCESSED = REPO / "data/processed/knowledge_docs_fenshui_2026-12-28.jsonl"
CHUNKS_PROCESSED = REPO / "data/processed/knowledge_chunks_fenshui_2026-12-28.jsonl"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_manifest_counts_and_scope() -> None:
    manifest = _load(MANIFEST)
    assert manifest["total_docs"] == 3
    assert manifest["existing_docs_before"] == 81
    assert manifest["expected_total_after_import"] == 84
    assert manifest["by_sub_type"] == {"blue_and_white": 3}
    assert manifest["by_craft_type"] == {"ceramic": 3}
    assert manifest["by_doc_type"] == {"technique": 3}
    assert manifest["sub_type_completeness"] == 1.0
    assert manifest["chunks_count"] == 17


def test_sources_authoritative_and_traceable() -> None:
    docs = _load(MANIFEST)["docs"]
    assert len(docs) == 3 and len({d["doc_id"] for d in docs}) == 3
    hosts = sorted({d["source_url"].split("/")[2] for d in docs})
    assert hosts == ["jxgymsg.com", "tcsyq.jdz.gov.cn", "www.jxgymsg.cn"]
    for doc in docs:
        assert doc["doc_id"].startswith("kb-blue_and_white-")
        assert doc["sub_type"] == "blue_and_white" and doc["craft_type"] == "ceramic"
        assert doc["title"] and doc["source_url"].startswith("https://")
        assert doc["content_sha256"] and doc["char_count"] >= 500
        assert doc["license"] and doc["published_at"]
    assert {d["author"] for d in docs} >= {"周秀丽"}


def test_chunks_manifest_consistent() -> None:
    chunks = _load(CHUNKS)
    assert chunks["document_count"] == 3
    assert chunks["indexed_document_count"] == 3
    assert chunks["chunk_count"] == 17
    assert chunks["skipped"] == []
    assert chunks["chunks_by_craft_type"] == {"ceramic": 17}
    assert chunks["chunking"]["chunk_size"] == 400


def test_processed_content_if_present() -> None:
    if not DOCS_PROCESSED.is_file() or not CHUNKS_PROCESSED.is_file():
        pytest.skip("data/processed 正文不入 Git，干净克隆跳过正文校验")
    rows = [json.loads(line) for line in DOCS_PROCESSED.read_text(encoding="utf-8").splitlines() if line.strip()]
    manifest = _load(MANIFEST)
    assert len(rows) == 3
    by_id = {r["doc_id"]: r for r in rows}
    for meta in manifest["docs"]:
        row = by_id[meta["doc_id"]]
        assert hashlib.sha256(row["content"].encode("utf-8")).hexdigest() == meta["content_sha256"]
        assert len(row["content"]) == meta["char_count"]
    chunks = [json.loads(line) for line in CHUNKS_PROCESSED.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(chunks) == 17
    assert all(c["parent_doc_id"] in by_id for c in chunks)
    assert {c["doc_id"] for c in chunks} == set(by_id)
    # 所有切片均提及或围绕青花分水主题，避免脏文本混入
    assert any("分水" in c["content"] for c in chunks)
    assert all(c["char_count"] > 0 for c in chunks)
