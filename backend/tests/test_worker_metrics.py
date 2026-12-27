"""Worker 指标暴露测试：/metrics 轻量 HTTP 服务、指标装配与端口配置校验。"""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.observability import MetricsRegistry, start_metrics_http_server
from app.db.session import Database
from app.worker.handlers import build_stack_for_worker


async def _http_get(port: int, path: str) -> tuple[str, str]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii"))
    await writer.drain()
    raw = await reader.read()
    writer.close()
    await writer.wait_closed()
    text = raw.decode("utf-8", errors="replace")
    head, _, body = text.partition("\r\n\r\n")
    return head.splitlines()[0] if head else "", body


def test_start_metrics_http_server_exposes_registry_metrics() -> None:
    registry = MetricsRegistry()
    registry.observe_llm(
        provider="bailian",
        model="qwen-plus",
        success=True,
        usage={"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
        cost=0.0003,
        price_version="bailian-v1",
    )

    async def scenario() -> None:
        server = await start_metrics_http_server(registry, host="127.0.0.1", port=0)
        port = int(server.sockets[0].getsockname()[1])
        try:
            status, body = await _http_get(port, "/metrics")
            assert status == "HTTP/1.1 200 OK"
            assert 'llm_tokens_total{kind="total_tokens",model="qwen-plus",provider="bailian"} 20' in body
            assert 'llm_cost_cny_total{model="qwen-plus",price_version="bailian-v1",provider="bailian"} 0.0003' in body
            assert (await _http_get(port, "/health/live"))[0] == "HTTP/1.1 200 OK"
            assert (await _http_get(port, "/unknown"))[0] == "HTTP/1.1 404 Not Found"
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_worker_stack_receives_metrics_registry() -> None:
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="postgresql+psycopg://user:pass@127.0.0.1:5432/heritagelink",
        jwt_secret_key="test-secret",
        worker_metrics_port=9100,
    )
    database = Database(settings.database_url)
    registry = MetricsRegistry()

    async def scenario() -> None:
        try:
            stack = build_stack_for_worker(
                settings,
                database=database,
                storage=None,
                publisher=None,
                metrics=registry,
            )
            assert stack.handlers._metrics is registry
        finally:
            await database.dispose()

    asyncio.run(scenario())


def test_worker_metrics_port_validation() -> None:
    settings = Settings(_env_file=None, app_env="test", worker_metrics_port=0)
    assert settings.worker_metrics_port == 0
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="test", worker_metrics_port=70000)
