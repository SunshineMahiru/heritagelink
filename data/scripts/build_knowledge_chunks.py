"""知识库文档切片与索引清单构建（P2-11 / P2-04）。

输入：`data/processed/knowledge_docs_*.jsonl`（采集脚本产出的知识库正文，不入库）。
输出：`data/processed/knowledge_chunks_*.jsonl`（切片正文 + 元数据，不入库）与
`data/processed/knowledge_chunks_manifest_*.json`（可核验的统计与参数清单）。
向量化：默认 `--embed-mode none` 仅产出切片；`--embed-mode bge` 需本地安装
`sentence-transformers` 与 BGE 模型（`BAAI/bge-base-zh-v1.5`），未安装时明确报错、不伪造向量。
切片字段与后端 `KnowledgeChunk` 对齐（doc_id/parent_doc_id/title/content/craft_type/sub_type/
doc_type/source/source_url/collected_at/chunk_index），仅作为导入素材，不直接写数据库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_CHUNK_SIZE = 400
DEFAULT_OVERLAP = 60
MIN_CHUNK_SIZE = 60
_SENTENCE_BREAK = re.compile(r"(?<=[。！？；!?;])")
_PUNCT_END = ("。", "！", "？", "；", "!", "?", ";")


def _normalize(text: str) -> str:
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", text.replace("\u3000", " ")).strip()
    # 段落换行转为句末标点/空格，保留分隔避免段落直接粘连。
    cleaned = re.sub(r"\s*\n+\s*", lambda m: "\n", cleaned)
    return cleaned


def _split_sentences(normalized: str) -> list[str]:
    sentences: list[str] = []
    for raw_line in normalized.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        for part in _SENTENCE_BREAK.split(line):
            item = part.strip()
            if item:
                sentences.append(item)
    return sentences


def chunk_text(text: str, *, chunk_size: int = DEFAULT_CHUNK_SIZE, overlap: int = DEFAULT_OVERLAP) -> list[str]:
    """按句子边界聚合切片，超长句强制切分；相邻块按完整句子保留 ``overlap`` 上下文。"""

    if chunk_size < MIN_CHUNK_SIZE:
        raise ValueError(f"chunk_size 不得小于 {MIN_CHUNK_SIZE}")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap 必须满足 0 <= overlap < chunk_size")
    normalized = _normalize(text)
    if not normalized:
        return []
    sentences = _split_sentences(normalized)
    if not sentences:
        return []
    # 超长句按上限硬切，但每段之间不人为拼入半句残片。
    pieces: list[str] = []
    for sentence in sentences:
        if len(sentence) <= chunk_size:
            pieces.append(sentence)
            continue
        start = 0
        while start < len(sentence):
            pieces.append(sentence[start : start + chunk_size])
            start += chunk_size - overlap if overlap and start + chunk_size < len(sentence) else chunk_size

    chunks: list[str] = []
    current = ""
    current_sentences: list[str] = []
    for piece in pieces:
        candidate = f"{current}{piece}" if current else piece
        if len(candidate) <= chunk_size:
            current = candidate
            current_sentences.append(piece)
            continue
        if current:
            chunks.append(current.strip())
            tail_sentences: list[str] = []
            tail_len = 0
            for sentence in reversed(current_sentences):
                if tail_len + len(sentence) > overlap:
                    break
                tail_sentences.insert(0, sentence)
                tail_len += len(sentence)
            tail = "".join(tail_sentences)
            if tail and tail_len + len(piece) <= chunk_size:
                current = f"{tail}{piece}"
                current_sentences = tail_sentences + [piece]
            else:
                current = piece
                current_sentences = [piece]
        else:
            current = piece
            current_sentences = [piece]
    if current.strip():
        chunks.append(current.strip())
    return [chunk for chunk in chunks if chunk]


def build_chunks(
    docs: list[dict[str, Any]],
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """把知识库文档切分为后端可导入的 chunk 记录并返回统计摘要。"""

    records: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    by_craft: dict[str, int] = {}
    seen_doc_ids: set[str] = set()
    for doc in docs:
        doc_id = str(doc.get("doc_id") or "").strip()
        title = str(doc.get("title") or "").strip()
        content = str(doc.get("content") or "")
        if not doc_id or not title:
            skipped.append({"doc_id": doc_id or "<missing>", "reason": "missing_doc_id_or_title"})
            continue
        if doc_id in seen_doc_ids:
            skipped.append({"doc_id": doc_id, "reason": "duplicate_doc_id"})
            continue
        source_url = str(doc.get("source_url") or "").strip()
        collected_at = str(doc.get("collected_at") or "").strip()
        if not source_url or not collected_at:
            skipped.append({"doc_id": doc_id, "reason": "missing_source_or_collected_at"})
            continue
        chunks = chunk_text(content, chunk_size=chunk_size, overlap=overlap)
        if not chunks:
            skipped.append({"doc_id": doc_id, "reason": "empty_content"})
            continue
        seen_doc_ids.add(doc_id)
        craft_type = str(doc.get("craft_type") or "general")
        for index, chunk in enumerate(chunks):
            records.append(
                {
                    "chunk_id": f"{doc_id}#{index:03d}",
                    "parent_doc_id": doc_id,
                    "doc_id": doc_id,
                    "title": title,
                    "content": chunk,
                    "chunk_index": index,
                    "char_count": len(chunk),
                    "craft_type": craft_type,
                    "sub_type": doc.get("sub_type"),
                    "doc_type": str(doc.get("doc_type") or "technique"),
                    "source": str(doc.get("source") or "中国非物质文化遗产网"),
                    "source_url": source_url,
                    "collected_at": collected_at,
                    "content_sha256": hashlib.sha256(chunk.encode("utf-8")).hexdigest(),
                }
            )
            by_craft[craft_type] = by_craft.get(craft_type, 0) + 1
    summary = {
        "schema_version": "kb-chunks-v1",
        "chunking": {
            "chunk_size": chunk_size,
            "overlap": overlap,
            "unit": "characters",
        },
        "document_count": len(docs),
        "indexed_document_count": len(seen_doc_ids),
        "chunk_count": len(records),
        "skipped": skipped,
        "chunks_by_craft_type": dict(sorted(by_craft.items())),
        "embedding": {
            "enabled": False,
            "model": None,
            "note": "仅切分；向量化由 embed 步骤按 BGE 配置另行执行",
        },
    }
    return records, summary


def load_documents(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"知识库正文第 {line_no} 行不是合法 JSON") from exc
        if not isinstance(row, dict):
            raise ValueError(f"知识库正文第 {line_no} 行必须为对象")
        rows.append(row)
    return rows


def build_bge_embeddings(
    chunks: list[dict[str, Any]], *, model_name: str = "BAAI/bge-base-zh-v1.5"
) -> list[list[float]]:
    """本地 BGE 向量化；依赖缺失时明确报错，不返回占位向量。"""

    try:
        from sentence_transformers import SentenceTransformer  # type: ignore
    except ImportError as exc:  # pragma: no cover - 依赖本地模型环境
        raise RuntimeError("未安装 sentence-transformers，无法生成本地 BGE 向量；请安装后重试") from exc
    model = SentenceTransformer(model_name, device="cpu")  # pragma: no cover - 需本地模型权重
    vectors = model.encode([item["content"] for item in chunks], normalize_embeddings=True, batch_size=16)
    return [[round(float(value), 6) for value in vector] for vector in vectors]  # pragma: no cover


def write_chunks(
    chunks: list[dict[str, Any]],
    summary: dict[str, Any],
    output_path: str | Path,
    manifest_path: str | Path | None = None,
    *,
    embeddings: list[list[float]] | None = None,
) -> dict[str, Any]:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as handle:
        for index, chunk in enumerate(chunks):
            record = dict(chunk)
            if embeddings is not None:
                record["embedding"] = embeddings[index]
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    summary = {
        **summary,
        "generated_at": datetime.now(UTC).isoformat(),
        "output_file": out.name,
        "output_sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
    }
    if summary.get("embedding", {}).get("enabled"):
        summary["embedding"]["dimension"] = len(embeddings[0]) if embeddings else 0
        summary["embedding"]["vectors"] = len(embeddings or [])
    if manifest_path is not None:
        manifest = Path(manifest_path)
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(description="知识库文档切片与清单构建（P2-11）")
    parser.add_argument("--input", required=True, help="处理后的知识库正文 JSONL")
    parser.add_argument("--output", required=True, help="切片 JSONL 输出（不入库）")
    parser.add_argument("--manifest", default=None, help="统计清单 JSON 输出")
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    parser.add_argument("--overlap", type=int, default=DEFAULT_OVERLAP)
    parser.add_argument("--embed", choices=["none", "bge"], default="none")
    parser.add_argument("--bge-model", default="BAAI/bge-base-zh-v1.5")
    args = parser.parse_args(argv)

    documents = load_documents(args.input)
    chunks, summary = build_chunks(documents, chunk_size=args.chunk_size, overlap=args.overlap)
    embeddings = None
    if args.embed == "bge":
        embeddings = build_bge_embeddings(chunks, model_name=args.bge_model)
        summary["embedding"] = {
            "enabled": True,
            "model": args.bge_model,
            "dimension": len(embeddings[0]) if embeddings else 0,
            "vectors": len(embeddings),
        }
    result = write_chunks(chunks, summary, args.output, args.manifest, embeddings=embeddings)
    print(
        json.dumps(
            {"chunk_count": result["chunk_count"], "skipped": len(result["skipped"])},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
