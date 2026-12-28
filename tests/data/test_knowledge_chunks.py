"""知识库切片脚本测试（P2-11）：切片边界、重叠、元数据保留与错误输入。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "data" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import build_knowledge_chunks as chunks_module  # noqa: E402


def _doc(doc_id: str = "doc-1", content: str | None = None, **overrides) -> dict:
    payload = {
        "doc_id": doc_id,
        "craft_type": "ceramic",
        "sub_type": "blue_and_white",
        "title": "青花瓷分水技法",
        "content": (
            content
            if content is not None
            else (
                "青花瓷绘制讲究分水技法。"
                "分水是通过控制含水量的多少在坯体上形成不同浓淡层次的青花料。"
                "清代青花瓷的分水技法达到高峰，画面层次丰富。"
            )
        ),
        "doc_type": "technique",
        "source": "中国非物质文化遗产网",
        "source_url": f"https://www.ihchina.cn/diaoyan_details/{doc_id}.html",
        "collected_at": "2026-12-16T23:47:47+08:00",
    }
    payload.update(overrides)
    return payload


def test_chunk_text_respects_size_and_overlap() -> None:
    text = "。".join(f"这是第{i}句关于青花瓷分水技法的说明" for i in range(1, 30)) + "。"
    chunks = chunks_module.chunk_text(text, chunk_size=80, overlap=20)
    assert len(chunks) > 3
    assert all(0 < len(chunk) <= 80 + 10 for chunk in chunks)
    # 相邻切片按完整句子保留上下文重叠（上一块最后一句作为下一块开头，不出现半句残片）
    last_sentence = chunks[0].split("。")[-2] + "。"
    assert chunks[0].endswith("。")
    assert chunks[1].startswith(last_sentence)
    assert chunks_module.chunk_text("   \n  ") == []
    with pytest.raises(ValueError):
        chunks_module.chunk_text(text, chunk_size=20)
    with pytest.raises(ValueError):
        chunks_module.chunk_text(text, chunk_size=100, overlap=100)
    # 超长句按 chunk_size 切分
    long_chunks = chunks_module.chunk_text("字" * 900, chunk_size=300, overlap=0)
    assert len(long_chunks) == 3 and all(len(item) == 300 for item in long_chunks)


def test_build_chunks_preserves_metadata_and_requires_source() -> None:
    docs = [
        _doc("doc-1"),
        _doc(
            "doc-2",
            content="另一篇关于苏绣针法的说明。" * 10,
            craft_type="embroidery",
            sub_type="su_xiu",
        ),
        _doc("doc-3", source_url=""),
        _doc("doc-4", content=""),
        _doc("doc-1", content="重复 doc_id"),
    ]
    records, summary = chunks_module.build_chunks(docs, chunk_size=100, overlap=10)
    assert len(records) == summary["chunk_count"]
    assert summary["indexed_document_count"] == 2
    reasons = {item["reason"] for item in summary["skipped"]}
    assert {
        "missing_source_or_collected_at",
        "empty_content",
        "duplicate_doc_id",
    } <= reasons
    first = records[0]
    assert first["chunk_id"] == "doc-1#000" and first["parent_doc_id"] == "doc-1"
    assert first["source_url"].startswith("https://www.ihchina.cn/") and first["collected_at"]
    assert first["content_sha256"] and first["chunk_index"] == 0
    assert all(record["craft_type"] in {"ceramic", "embroidery"} for record in records)
    assert summary["chunks_by_craft_type"]["ceramic"] > 0 and summary["chunks_by_craft_type"]["embroidery"] > 0
    assert summary["embedding"]["enabled"] is False


def test_write_chunks_is_deterministic(tmp_path: Path) -> None:
    documents = [_doc("doc-a"), _doc("doc-b", content="粉彩瓷釉上彩绘色彩柔和。" * 20)]
    records, summary = chunks_module.build_chunks(documents, chunk_size=120, overlap=20)
    out = tmp_path / "chunks.jsonl"
    manifest = tmp_path / "manifest.json"
    first = chunks_module.write_chunks(records, summary, out, manifest)
    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == len(records) and lines == records
    assert first["output_sha256"] and Path(manifest).is_file()
    again = chunks_module.write_chunks(records, summary, tmp_path / "chunks2.jsonl", tmp_path / "manifest2.json")
    assert again["output_sha256"] == first["output_sha256"]


def test_load_documents_and_bge_dependency_error(tmp_path: Path) -> None:
    source = tmp_path / "docs.jsonl"
    source.write_text(
        json.dumps(_doc("doc-1"), ensure_ascii=False) + "\n" + json.dumps(_doc("doc-2"), ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    assert len(chunks_module.load_documents(source)) == 2
    broken = tmp_path / "broken.jsonl"
    broken.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        chunks_module.load_documents(broken)

    records, _ = chunks_module.build_chunks(chunks_module.load_documents(source))
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        with pytest.raises(RuntimeError):
            chunks_module.build_bge_embeddings(records)
    else:  # pragma: no cover - 仅在安装本地向量化依赖时执行
        pytest.skip("本机已安装 sentence-transformers，跳过缺依赖报错用例")
