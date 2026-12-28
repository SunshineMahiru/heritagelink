#!/usr/bin/env python3
"""知识库切片向量化与 PgVector 落库（P2-11）。

流程：
1. 读取 ``build_knowledge_chunks.py`` 产出的切片 JSONL（含 content 等字段）；
2. 调用独立 BGE Embedding 服务 ``POST /embed`` 分批生成向量（不本地重复加载模型、不伪造向量）；
3. 写出带 embedding 的 JSONL 与可核验清单（正文不入库 / 仅本地 processed 目录）；
4. 可选 ``--database-url``：幂等写入 PostgreSQL ``knowledge_docs``（父文档 + 子分块向量，
   embedding_model/version 按服务响应填写）；
5. 可选 ``--verify-query``：调用同一 Embedding 服务生成查询向量并执行 PgVector 余弦 Top-K 检索，
   输出真实检索结果作为检索自检证据。

示例：
  python data/scripts/index_knowledge_vectors.py \
    --chunks data/processed/knowledge_chunks_2026-12-25.jsonl \
    --documents data/processed/knowledge_docs_2026-12-16.jsonl \
    --out data/processed/knowledge_vectors_2026-12-25.jsonl \
    --manifest data/knowledge/vectors_manifest_2026-12-25.json \
    --embedding-url http://127.0.0.1:8101 \
    --database-url postgresql://postgres@127.0.0.1:5432/postgres \
    --verify-query "青花瓷分水技法"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_EMBEDDING_URL = "http://127.0.0.1:8101"
DEFAULT_BATCH_SIZE = 32
DEFAULT_TIMEOUT_SECONDS = 60.0


def batched(items: Sequence[Any], batch_size: int) -> Iterator[Sequence[Any]]:
    if batch_size < 1:
        raise ValueError("batch_size 必须大于等于 1")
    for start in range(0, len(items), batch_size):
        yield items[start : start + batch_size]


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} 第 {line_no} 行不是合法 JSON") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{path} 第 {line_no} 行必须为对象")
        rows.append(row)
    return rows


def validate_embed_payload(payload: Any, *, expected_count: int) -> tuple[list[list[float]], dict[str, Any]]:
    """校验 /embed 响应并返回 ``(embeddings, meta)``。"""

    if not isinstance(payload, dict):
        raise RuntimeError("Embedding 服务响应必须为 JSON 对象")
    embeddings = payload.get("embeddings")
    if not isinstance(embeddings, list) or len(embeddings) != expected_count:
        raise RuntimeError("Embedding 响应向量条数与请求不一致")
    vectors: list[list[float]] = []
    dimension: int | None = None
    for item in embeddings:
        if not isinstance(item, list) or not item:
            raise RuntimeError("Embedding 向量格式不合法")
        if dimension is None:
            dimension = len(item)
        elif len(item) != dimension:
            raise RuntimeError("Embedding 响应内向量维度不一致")
        try:
            vector = [float(value) for value in item]
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Embedding 向量包含非数值元素") from exc
        if any(value != value or value in {float("inf"), float("-inf")} for value in vector):
            raise RuntimeError("Embedding 向量包含非法数值")
        vectors.append(vector)
    meta = {
        "model": str(payload.get("model") or ""),
        "model_version": str(payload.get("model_version") or ""),
        "dimension": int(payload.get("dimension") or dimension or 0),
    }
    if not meta["model"] or not meta["model_version"]:
        raise RuntimeError("Embedding 响应缺少 model 或 model_version")
    if meta["dimension"] != dimension:
        raise RuntimeError("Embedding 响应 dimension 与向量长度不一致")
    return vectors, meta


def embed_texts(
    base_url: str,
    texts: Sequence[str],
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    api_token: str | None = None,
    session: Any | None = None,
    normalize: bool = True,
) -> tuple[list[list[float]], dict[str, Any]]:
    """调用 Embedding 服务 ``POST /embed``。"""

    import requests

    headers = {"Content-Type": "application/json"}
    if api_token:
        headers["X-Internal-Token"] = api_token
    url = base_url.rstrip("/") + "/embed"
    client = session or requests
    try:
        response = client.post(
            url,
            json={"texts": list(texts), "normalize": normalize},
            headers=headers,
            timeout=timeout_seconds,
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Embedding 服务请求失败：{type(exc).__name__}") from exc
    if getattr(response, "status_code", None) != 200:
        raise RuntimeError(f"Embedding 服务返回状态码 {getattr(response, 'status_code', 'unknown')}")
    try:
        payload = response.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Embedding 服务响应不是合法 JSON") from exc
    return validate_embed_payload(payload, expected_count=len(texts))


def embed_chunks(
    chunks: list[dict[str, Any]],
    *,
    base_url: str,
    batch_size: int = DEFAULT_BATCH_SIZE,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    api_token: str | None = None,
    session: Any | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """为切片补全向量；模型版本与维度跨批次保持一致。"""

    if not chunks:
        raise ValueError("切片列表为空，无法向量化")
    embedded: list[dict[str, Any]] = []
    meta: dict[str, Any] | None = None
    batches = list(batched(chunks, batch_size))
    for batch in batches:
        texts = []
        for chunk in batch:
            content = str(chunk.get("content") or "").strip()
            if not content:
                raise ValueError(f"切片缺少 content：{chunk.get('chunk_id', '<unknown>')}")
            title = str(chunk.get("title") or "").strip()
            # 编码时拼接标题作为上下文，缓解“它/该工艺”等指代在脱离父文档后语义漂移（A-ML-10）。
            texts.append(f"{title}\n{content}" if title else content)
        vectors, batch_meta = embed_texts(
            base_url,
            texts,
            timeout_seconds=timeout_seconds,
            api_token=api_token,
            session=session,
        )
        if meta is None:
            meta = {**batch_meta, "batches": 0, "vectors": 0}
        elif (batch_meta["model"], batch_meta["model_version"], batch_meta["dimension"]) != (
            meta["model"],
            meta["model_version"],
            meta["dimension"],
        ):
            raise RuntimeError("不同批次的 Embedding 模型版本或维度不一致")
        meta["batches"] = int(meta["batches"]) + 1
        meta["vectors"] = int(meta["vectors"]) + len(vectors)
        for chunk, vector in zip(batch, vectors, strict=True):
            embedded.append({**chunk, "embedding": vector})
        if on_progress is not None:
            on_progress(min(len(embedded), len(chunks)), len(chunks))
    assert meta is not None
    return embedded, meta


def write_embedded_chunks(path: str | Path, records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with out.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
    return {
        "output_file": out.name,
        "output_sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
        "written": count,
    }


def _sync_database_url(database_url: str) -> str:
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url.split("://", 1)[1]
    return database_url


def _load_document_contents(path: str | Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    docs: dict[str, dict[str, Any]] = {}
    for row in load_jsonl(path):
        doc_id = str(row.get("doc_id") or "").strip()
        if doc_id:
            docs[doc_id] = row
    return docs


def import_to_postgres(
    database_url: str,
    chunks: list[dict[str, Any]],
    *,
    documents_path: str | Path | None = None,
    rebuild_all: bool = False,
) -> dict[str, Any]:
    """幂等写入 knowledge_docs（父文档 + 带向量子分块）；不提交任何正文到 Git。

    - 子块按 ``UNIQUE(parent_doc_id, chunk_index)`` UPSERT，保留既有自增 ``id``，历史引用不失效；
    - 父文档按稳定来源键 ``source_url`` 匹配，避免标题微调产生孤儿行；
    - 写入前校验向量模型版本与库内已存向量一致，不一致须显式 ``rebuild_all=True`` 全量重建。
    """

    import psycopg

    documents = _load_document_contents(documents_path)
    groups: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    signatures: set[tuple[str, str]] = set()
    for chunk in chunks:
        if "embedding" not in chunk or not isinstance(chunk["embedding"], list):
            raise ValueError("切片缺少 embedding，需先执行向量化")
        model = str(chunk.get("embedding_model") or "").strip()
        version = str(chunk.get("embedding_model_version") or "").strip()
        if not model or not version:
            raise RuntimeError("切片缺少 embedding_model 或 embedding_model_version，无法校验向量空间一致性")
        signatures.add((model, version))
        parent_doc_id = str(chunk.get("parent_doc_id") or chunk.get("doc_id") or "").strip()
        if not parent_doc_id:
            raise ValueError("切片缺少 parent_doc_id")
        groups.setdefault(parent_doc_id, []).append(chunk)
    if len(signatures) != 1:
        raise RuntimeError(f"本批切片包含多个向量模型版本：{sorted(signatures)}，拒绝混写")
    expected_signature = next(iter(signatures))

    parent_count = 0
    chunk_count = 0
    with psycopg.connect(_sync_database_url(database_url)) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT DISTINCT embedding_model, embedding_model_version FROM knowledge_docs "
                "WHERE embedding IS NOT NULL AND embedding_model IS NOT NULL LIMIT 3"
            )
            existing_signatures = {(str(row[0]), str(row[1])) for row in cursor.fetchall()}
            if existing_signatures and existing_signatures != {expected_signature}:
                if not rebuild_all:
                    raise RuntimeError(
                        "知识库已有向量模型版本与本次导入不一致（"
                        f"existing={sorted(existing_signatures)}, incoming={expected_signature}），"
                        "拒绝混用不同向量空间；确认全量重建请显式传入 --rebuild-all"
                    )
                if rebuild_all:
                    cursor.execute("DELETE FROM knowledge_docs WHERE parent_doc_id IS NOT NULL")
            for parent_doc_id, items in groups.items():
                items.sort(key=lambda item: int(item.get("chunk_index") or 0))
                first = items[0]
                parent_meta = documents.get(parent_doc_id, {})
                title = str(parent_meta.get("title") or first.get("title") or "")
                content = str(parent_meta.get("content") or "\n".join(str(item.get("content") or "") for item in items))
                source = str(parent_meta.get("source") or first.get("source") or "")
                source_url = str(parent_meta.get("source_url") or first.get("source_url") or "")
                craft_type = str(parent_meta.get("craft_type") or first.get("craft_type") or "general")
                sub_type = parent_meta.get("sub_type", first.get("sub_type"))
                doc_type = str(parent_meta.get("doc_type") or first.get("doc_type") or "technique")
                collected_at = str(parent_meta.get("collected_at") or first.get("collected_at") or "")
                if not title or not source_url or not collected_at:
                    raise ValueError(f"文档 {parent_doc_id} 缺少 title/source_url/collected_at")
                cursor.execute(
                    "SELECT id FROM knowledge_docs WHERE parent_doc_id IS NULL "
                    "AND source_url = %s ORDER BY id LIMIT 1",
                    (source_url,),
                )
                existing = cursor.fetchone()
                if existing is not None:
                    parent_id = int(existing[0])
                    cursor.execute(
                        "UPDATE knowledge_docs SET craft_type=%s, sub_type=%s, title=%s, content=%s, "
                        "source=%s, doc_type=%s, collected_at=%s, index_status='indexed' WHERE id=%s",
                        (craft_type, sub_type, title, content, source, doc_type, collected_at, parent_id),
                    )
                else:
                    cursor.execute(
                        "INSERT INTO knowledge_docs "
                        "(craft_type, sub_type, title, content, source, source_url, doc_type, "
                        "chunk_index, parent_doc_id, collected_at, index_status) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, 0, NULL, %s, 'indexed') RETURNING id",
                        (craft_type, sub_type, title, content, source, source_url, doc_type, collected_at),
                    )
                    parent_id = int(cursor.fetchone()[0])
                parent_count += 1
                for item in items:
                    vector = "[" + ",".join(f"{float(value):.6f}" for value in item["embedding"]) + "]"
                    cursor.execute(
                        "INSERT INTO knowledge_docs "
                        "(craft_type, sub_type, title, content, source, source_url, doc_type, "
                        "embedding, embedding_model, embedding_model_version, chunk_index, parent_doc_id, "
                        "collected_at, index_status) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s, %s, %s, 'indexed') "
                        "ON CONFLICT (parent_doc_id, chunk_index) DO UPDATE SET "
                        "craft_type = EXCLUDED.craft_type, sub_type = EXCLUDED.sub_type, "
                        "title = EXCLUDED.title, content = EXCLUDED.content, source = EXCLUDED.source, "
                        "source_url = EXCLUDED.source_url, doc_type = EXCLUDED.doc_type, "
                        "embedding = EXCLUDED.embedding, embedding_model = EXCLUDED.embedding_model, "
                        "embedding_model_version = EXCLUDED.embedding_model_version, "
                        "collected_at = EXCLUDED.collected_at, index_status = 'indexed'",
                        (
                            str(item.get("craft_type") or craft_type),
                            item.get("sub_type", sub_type),
                            str(item.get("title") or title),
                            str(item["content"]),
                            str(item.get("source") or source),
                            str(item.get("source_url") or source_url),
                            str(item.get("doc_type") or doc_type),
                            vector,
                            expected_signature[0],
                            expected_signature[1],
                            int(item.get("chunk_index") or 0),
                            parent_id,
                            str(item.get("collected_at") or collected_at),
                        ),
                    )
                    chunk_count += 1
                # 只删除本次分块数量变少后多出的末尾子块，保留其余既有主键。
                cursor.execute(
                    "DELETE FROM knowledge_docs WHERE parent_doc_id = %s AND chunk_index >= %s",
                    (parent_id, len(items)),
                )
        connection.commit()
    return {"documents": parent_count, "chunks": chunk_count, "embedding_model": expected_signature[0]}


def verify_vector_search(
    database_url: str,
    *,
    query: str,
    base_url: str,
    top_k: int = 3,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    api_token: str | None = None,
    craft_type: str | None = None,
) -> list[dict[str, Any]]:
    """调用 Embedding 服务生成查询向量并执行 PgVector 余弦 Top-K 检索自检。"""

    import psycopg

    vectors, _meta = embed_texts(base_url, [query], timeout_seconds=timeout_seconds, api_token=api_token)
    query_vector = "[" + ",".join(f"{float(value):.6f}" for value in vectors[0]) + "]"
    clauses = ["index_status = 'indexed'", "parent_doc_id IS NOT NULL", "embedding IS NOT NULL"]
    params: list[Any] = [query_vector]
    if craft_type:
        clauses.append("craft_type = %s")
        params.append(craft_type)
    params.append(query_vector)
    params.append(top_k)
    sql = (
        "SELECT id AS doc_id, parent_doc_id, title, left(content, 200) AS snippet, source, source_url, "
        "craft_type, sub_type, chunk_index, 1 - (embedding <=> %s::vector) AS similarity "
        "FROM knowledge_docs WHERE " + " AND ".join(clauses) + " "
        "ORDER BY embedding <=> %s::vector ASC, id DESC LIMIT %s"
    )
    with psycopg.connect(_sync_database_url(database_url)) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            columns = [item.name for item in cursor.description]
    results = []
    for row in rows:
        item = dict(zip(columns, row, strict=True))
        item["similarity"] = round(float(item["similarity"]), 6)
        results.append(item)
    return results


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - CLI 入口
    parser = argparse.ArgumentParser(description="知识库切片 BGE 向量化与 PgVector 落库（P2-11）")
    parser.add_argument("--chunks", required=True, help="build_knowledge_chunks.py 产出的切片 JSONL")
    parser.add_argument("--documents", default=None, help="知识库正文 JSONL（用于写入父文档全文）")
    parser.add_argument("--out", required=True, help="带 embedding 的切片 JSONL 输出（不入库）")
    parser.add_argument("--manifest", default=None, help="向量化与落库统计清单输出")
    parser.add_argument(
        "--embedding-url",
        default=os.environ.get("EMBEDDING_BASE_URL") or DEFAULT_EMBEDDING_URL,
        help="Embedding 服务地址（默认读 EMBEDDING_BASE_URL）",
    )
    parser.add_argument("--api-token", default=os.environ.get("EMBEDDING_API_TOKEN") or None)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--timeout-seconds", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--database-url", default=None, help="PostgreSQL/PgVector 连接串；提供则落库")
    parser.add_argument("--verify-query", default=None, help="落库后用真实查询向量执行检索自检")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument(
        "--rebuild-all",
        action="store_true",
        help="库内已有向量模型版本与本次不一致时，显式删除全部子块后全量重建（会重建子块主键）",
    )
    args = parser.parse_args(argv)

    started = time.time()
    chunks = load_jsonl(args.chunks)

    def progress(done: int, total: int) -> None:
        print(f"[embed] {done}/{total}", flush=True)

    embedded, meta = embed_chunks(
        chunks,
        base_url=args.embedding_url,
        batch_size=args.batch_size,
        timeout_seconds=args.timeout_seconds,
        api_token=args.api_token,
        on_progress=progress,
    )
    for record in embedded:
        record["embedding_model"] = meta["model"]
        record["embedding_model_version"] = meta["model_version"]
    output = write_embedded_chunks(args.out, embedded)
    chunks_path = Path(args.chunks)
    summary: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "source_chunks": chunks_path.name,
        "source_chunks_sha256": hashlib.sha256(chunks_path.read_bytes()).hexdigest(),
        "embedding_template": "title_newline_content_v2",
        "chunk_count": len(embedded),
        "model": meta["model"],
        "model_version": meta["model_version"],
        "dimension": meta["dimension"],
        "batches": meta["batches"],
        "vectors": meta["vectors"],
        "output_file": output["output_file"],
        "output_sha256": output["output_sha256"],
        "embedding_seconds": round(time.time() - started, 2),
    }
    if args.database_url:
        summary["database_import"] = import_to_postgres(
            args.database_url, embedded, documents_path=args.documents, rebuild_all=args.rebuild_all
        )
    if args.verify_query and args.database_url:
        verified = verify_vector_search(
            args.database_url,
            query=args.verify_query,
            base_url=args.embedding_url,
            top_k=args.top_k,
            timeout_seconds=args.timeout_seconds,
            api_token=args.api_token,
        )
        summary["verification"] = {
            "query": args.verify_query,
            "top_k": args.top_k,
            "results": [{key: value for key, value in item.items() if key != "snippet"} for item in verified],
        }
    if args.manifest:
        manifest_path = Path(args.manifest)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps({k: summary[k] for k in ("chunk_count", "model", "model_version", "dimension")}, ensure_ascii=False)
    )
    if "database_import" in summary:
        print(json.dumps({"database_import": summary["database_import"]}, ensure_ascii=False))
    if "verification" in summary:
        for item in summary["verification"]["results"]:
            print(f"[verify] {item['similarity']:.4f} {item['title']} ({item['craft_type']}/{item.get('sub_type')})")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
