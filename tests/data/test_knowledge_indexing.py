"""知识库向量化脚本单元测试（P2-11）：分批、响应校验与文件写出。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from data.scripts.index_knowledge_vectors import (
    batched,
    embed_chunks,
    validate_embed_payload,
    write_embedded_chunks,
)


class FakeResponse:
    def __init__(self, status_code: int, payload: object):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        return self._payload


class FakeSession:
    def __init__(self, *, status_code: int = 200) -> None:
        self.status_code = status_code
        self.calls: list[dict] = []

    def post(self, url: str, *, json: dict, headers: dict, timeout: float) -> FakeResponse:
        self.calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        count = len(json["texts"])
        if self.status_code != 200:
            return FakeResponse(self.status_code, {"error": {"code": "FAILED"}})
        return FakeResponse(
            200,
            {
                "model": "BAAI/bge-base-zh-v1.5",
                "model_version": "bge-base-zh-v1.5",
                "dimension": 3,
                "embeddings": [[0.1, 0.2, 0.3] for _ in range(count)],
            },
        )


def test_batched_and_validate_payload() -> None:
    assert [list(batch) for batch in batched([1, 2, 3, 4, 5], 2)] == [[1, 2], [3, 4], [5]]
    with pytest.raises(ValueError):
        list(batched([1], 0))

    vectors, meta = validate_embed_payload(
        {"model": "m", "model_version": "v1", "dimension": 2, "embeddings": [[1, 2]]},
        expected_count=1,
    )
    assert vectors == [[1.0, 2.0]]
    assert meta == {"model": "m", "model_version": "v1", "dimension": 2}
    for bad in (
        {"embeddings": [[1, 2]]},
        {"model": "m", "model_version": "v", "dimension": 3, "embeddings": [[1, 2]]},
        {"model": "m", "model_version": "v", "dimension": 2, "embeddings": []},
        {"model": "m", "model_version": "v", "dimension": 2, "embeddings": [["x", 2]]},
        {"model": "m", "model_version": "v", "dimension": 2, "embeddings": [[float("nan"), 2]]},
    ):
        with pytest.raises(RuntimeError):
            validate_embed_payload(bad, expected_count=1)


def test_embed_chunks_batches_and_consistency() -> None:
    chunks = [
        {"chunk_id": f"d#{i:03d}", "parent_doc_id": "d", "content": f"内容{i}", "chunk_index": i} for i in range(5)
    ]
    session = FakeSession()
    progress: list[tuple[int, int]] = []
    embedded, meta = embed_chunks(
        chunks,
        base_url="http://embedding.test:8101",
        batch_size=2,
        api_token="tok",
        session=session,
        on_progress=lambda done, total: progress.append((done, total)),
    )
    assert len(embedded) == 5 and all(len(item["embedding"]) == 3 for item in embedded)
    assert meta["batches"] == 3 and meta["vectors"] == 5
    assert meta["model"] == "BAAI/bge-base-zh-v1.5"
    assert progress == [(2, 5), (4, 5), (5, 5)]
    assert len(session.calls) == 3
    assert session.calls[0]["url"] == "http://embedding.test:8101/embed"
    assert session.calls[0]["headers"]["X-Internal-Token"] == "tok"
    assert session.calls[0]["json"] == {"texts": ["内容0", "内容1"], "normalize": True}


def test_embed_chunks_errors_and_write(tmp_path: Path) -> None:
    chunks = [{"chunk_id": "d#000", "parent_doc_id": "d", "content": "内容", "chunk_index": 0}]
    with pytest.raises(ValueError):
        embed_chunks([], base_url="http://x", session=FakeSession())
    with pytest.raises(ValueError):
        embed_chunks([{"chunk_id": "x", "content": "  "}], base_url="http://x", session=FakeSession())
    with pytest.raises(RuntimeError):
        embed_chunks(chunks, base_url="http://x", session=FakeSession(status_code=503))

    out = tmp_path / "vectors.jsonl"
    info = write_embedded_chunks(out, [{**chunks[0], "embedding": [0.1, 0.2]}])
    assert info["written"] == 1
    assert json.loads(out.read_text(encoding="utf-8"))["embedding"] == [0.1, 0.2]
