"""Embedding 服务（P2-11）契约测试：健康检查、令牌、输入校验与错误映射。"""

from __future__ import annotations

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from model.embedding.app import EmbeddingSettings, SentenceTransformerEncoder, create_app


class FakeEncoder:
    model_name = "fake-bge"
    model_version = "test-v1"
    dimension = 4

    def __init__(self, *, ready: bool = True, fail: bool = False) -> None:
        self.ready = ready
        self.fail = fail
        self.calls: list[tuple[list[str], bool]] = []

    def readiness(self) -> tuple[bool, str]:
        return (self.ready, "ok" if self.ready else "模型未加载")

    def encode(self, texts: list[str], *, normalize: bool = True) -> list[list[float]]:
        self.calls.append((list(texts), normalize))
        if self.fail:
            raise RuntimeError("boom")
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


def _client(encoder: FakeEncoder, *, token: str | None = "secret") -> TestClient:
    settings = EmbeddingSettings(
        expected_dimension=4,
        api_token=token,
        max_batch_size=2,
        max_text_chars=10,
    )
    return TestClient(create_app(settings, encoder=encoder))


def test_health_and_embed_success() -> None:
    encoder = FakeEncoder()
    client = _client(encoder)
    live = client.get("/health/live")
    assert live.status_code == 200 and live.json()["status"] == "ok"
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["model"] == "fake-bge"
    assert ready.json()["dimension"] == 4

    response = client.post(
        "/embed",
        headers={"X-Internal-Token": "secret"},
        json={"texts": ["青花瓷", "苏绣"], "normalize": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "fake-bge"
    assert body["model_version"] == "test-v1"
    assert body["dimension"] == 4
    assert body["normalized"] is False
    assert len(body["embeddings"]) == 2
    assert all(len(vector) == 4 for vector in body["embeddings"])
    assert encoder.calls == [(["青花瓷", "苏绣"], False)]


def test_embed_requires_token_when_configured() -> None:
    client = _client(FakeEncoder())
    missing = client.post("/embed", json={"texts": ["青花瓷"]})
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "UNAUTHORIZED"
    wrong = client.post("/embed", headers={"X-Internal-Token": "bad"}, json={"texts": ["青花瓷"]})
    assert wrong.status_code == 401


def test_embed_validation_limits() -> None:
    client = _client(FakeEncoder())
    headers = {"X-Internal-Token": "secret"}
    empty = client.post("/embed", headers=headers, json={"texts": []})
    assert empty.status_code == 422
    too_many = client.post("/embed", headers=headers, json={"texts": ["a", "b", "c"]})
    assert too_many.status_code == 400
    assert too_many.json()["error"]["code"] == "BATCH_TOO_LARGE"
    blank = client.post("/embed", headers=headers, json={"texts": ["  "]})
    assert blank.status_code == 400 and blank.json()["error"]["code"] == "INVALID_TEXT"
    too_long = client.post("/embed", headers=headers, json={"texts": ["x" * 11]})
    assert too_long.status_code == 400 and too_long.json()["error"]["code"] == "TEXT_TOO_LONG"
    extra = client.post("/embed", headers=headers, json={"texts": ["a"], "unknown": 1})
    assert extra.status_code == 422


def test_not_ready_and_encoder_failure() -> None:
    not_ready = _client(FakeEncoder(ready=False))
    assert not_ready.get("/health/ready").status_code == 503
    response = not_ready.post("/embed", headers={"X-Internal-Token": "secret"}, json={"texts": ["青花瓷"]})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "MODEL_NOT_READY"

    failing = _client(FakeEncoder(fail=True))
    response = failing.post("/embed", headers={"X-Internal-Token": "secret"}, json={"texts": ["青花瓷"]})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "EMBEDDING_FAILED"


def test_from_env_defaults_and_overrides() -> None:
    settings = EmbeddingSettings.from_env(
        {
            "EMBEDDING_MODEL": "BAAI/bge-base-zh-v1.5",
            "EMBEDDING_MODEL_VERSION": "v1",
            "EMBEDDING_DEVICE": "cpu",
            "EMBEDDING_API_TOKEN": "tok",
            "EMBEDDING_DIMENSION": "768",
            "EMBEDDING_MAX_BATCH_SIZE": "16",
            "EMBEDDING_MAX_TEXT_CHARS": "2000",
        }
    )
    assert settings.model_name == "BAAI/bge-base-zh-v1.5"
    assert settings.model_version == "v1"
    assert settings.api_token == "tok"
    assert settings.expected_dimension == 768
    assert settings.max_batch_size == 16
    assert settings.max_text_chars == 2000
    default = EmbeddingSettings.from_env({})
    assert default.model_name == "BAAI/bge-base-zh-v1.5"
    assert default.api_token is None


def test_lazy_load_is_single_flight_under_concurrent_cold_requests(monkeypatch) -> None:
    """IL660Z：并发冷请求只构建一次模型，其余线程等待并复用同一实例。"""

    state = {"init_count": 0, "init_threads": []}
    state_lock = threading.Lock()

    class FakeSentenceTransformer:
        def __init__(self, model_name: str, device: str = "cpu") -> None:
            with state_lock:
                state["init_count"] += 1
                state["init_threads"].append(threading.get_ident())
            # 拉长构造窗口，确保无锁实现会稳定复现重复加载
            time.sleep(0.08)
            self.model_name = model_name
            self.device = device

        def get_sentence_embedding_dimension(self) -> int:
            return 4

        def encode(self, texts, normalize_embeddings=True, batch_size=None, show_progress_bar=False):
            return [[0.25, 0.25, 0.25, 0.25] for _ in texts]

    import types

    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)

    encoder = SentenceTransformerEncoder(EmbeddingSettings(expected_dimension=4))

    def call_readiness() -> tuple[bool, str]:
        return encoder.readiness()

    def call_encode() -> list[list[float]]:
        return encoder.encode(["青花瓷"])

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(call_readiness) for _ in range(5)] + [pool.submit(call_encode) for _ in range(3)]
        ready_results = [future.result() for future in futures[:5]]
        encoded = [future.result() for future in futures[5:]]

    assert state["init_count"] == 1
    assert all(result == (True, "ok") for result in ready_results)
    assert encoded == [[[0.25, 0.25, 0.25, 0.25]]] * 3
    assert encoder.dimension == 4
