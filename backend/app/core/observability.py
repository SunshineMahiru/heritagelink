"""结构化日志与 Prometheus 指标（P3-13，任务计划 7.1）。

- ``MetricsRegistry`` 记录 HTTP 请求计数/耗时、LLM 调用次数/token/费用；
- ``GET /metrics`` 输出 Prometheus 文本格式，供监控告警抓取；
- ``JsonFormatter`` 输出单行 JSON 日志，不记录提示词正文、密码与令牌。
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_DURATION_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_labels(labels: Mapping[str, str] | None) -> str:
    if not labels:
        return ""
    parts = [f'{key}="{_escape_label(str(value))}"' for key, value in sorted(labels.items())]
    return "{" + ",".join(parts) + "}"


class MetricsRegistry:
    """进程内指标注册表（线程安全）；多进程部署时由各进程分别暴露后汇总。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, dict[tuple[tuple[str, str], ...], float]] = defaultdict(dict)
        self._histograms: dict[str, dict[tuple[tuple[str, str], ...], list[float]]] = defaultdict(dict)

    def inc(self, name: str, labels: Mapping[str, str] | None = None, value: float = 1.0) -> None:
        key = tuple(sorted((str(k), str(v)) for k, v in (labels or {}).items()))
        with self._lock:
            bucket = self._counters[name]
            bucket[key] = bucket.get(key, 0.0) + value

    def observe(self, name: str, value: float, labels: Mapping[str, str] | None = None) -> None:
        key = tuple(sorted((str(k), str(v)) for k, v in (labels or {}).items()))
        with self._lock:
            series = self._histograms[name].setdefault(key, [0.0] * (len(_DURATION_BUCKETS) + 2))
            for index, boundary in enumerate(_DURATION_BUCKETS):
                if value <= boundary:
                    series[index] += 1
            series[-2] += value
            series[-1] += 1

    def observe_http(self, *, method: str, route: str, status: int, duration_seconds: float) -> None:
        labels = {"method": method, "route": route, "status": str(status)}
        self.inc("http_requests_total", labels)
        self.observe("http_request_duration_seconds", duration_seconds, {"method": method, "route": route})

    def observe_llm(
        self,
        *,
        provider: str,
        model: str,
        success: bool,
        usage: Mapping[str, Any] | None = None,
        cost: float | None = None,
        price_version: str | None = None,
    ) -> None:
        self.inc("llm_calls_total", {"provider": provider, "model": model, "result": "success" if success else "error"})
        if usage:
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = usage.get(key)
                if isinstance(value, (int, float)):
                    self.inc("llm_tokens_total", {"provider": provider, "model": model, "kind": key}, float(value))
        if cost is not None:
            self.inc(
                "llm_cost_cny_total",
                {"provider": provider, "model": model, "price_version": str(price_version or "")},
                float(cost),
            )

    def render(self) -> str:
        """按 Prometheus 文本暴露格式输出全部指标。"""

        lines: list[str] = []
        with self._lock:
            counters = {name: dict(series) for name, series in self._counters.items()}
            histograms = {name: dict(series) for name, series in self._histograms.items()}
        for name in sorted(counters):
            lines.append(f"# TYPE {name} counter")
            for key in sorted(counters[name]):
                labels = dict(key)
                lines.append(f"{name}{_format_labels(labels)} {counters[name][key]:g}")
        for name in sorted(histograms):
            lines.append(f"# TYPE {name} histogram")
            for key in sorted(histograms[name]):
                values = histograms[name][key]
                base_labels = dict(key)
                for index, boundary in enumerate(_DURATION_BUCKETS):
                    bucket_labels = {**base_labels, "le": str(boundary)}
                    lines.append(f"{name}_bucket{_format_labels(bucket_labels)} {values[index]:g}")
                inf_labels = {**base_labels, "le": "+Inf"}
                lines.append(f"{name}_bucket{_format_labels(inf_labels)} {values[-1]:g}")
                lines.append(f"{name}_sum{_format_labels(base_labels)} {values[-2]:g}")
                lines.append(f"{name}_count{_format_labels(base_labels)} {values[-1]:g}")
        return "\n".join(lines) + ("\n" if lines else "")


class PrometheusMiddleware:
    """纯 ASGI 指标中间件（避免 BaseHTTPMiddleware 对流式响应的额外开销）。"""

    def __init__(self, app: ASGIApp, registry: MetricsRegistry) -> None:
        self.app = app
        self.registry = registry

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            route = scope.get("route")
            path = getattr(route, "path", scope.get("path", "unmatched"))
            self.registry.observe_http(
                method=scope.get("method", "GET"),
                route=path,
                status=status_code,
                duration_seconds=time.perf_counter() - started,
            )


def metrics_endpoint(registry: MetricsRegistry) -> PlainTextResponse:
    return PlainTextResponse(registry.render(), media_type="text/plain; version=0.0.4")


async def start_metrics_http_server(
    registry: MetricsRegistry, *, host: str = "0.0.0.0", port: int = 9100
) -> asyncio.AbstractServer:
    """启动只暴露 ``/metrics`` 与 ``/health/live`` 的轻量 HTTP 服务（Worker 进程用）。

    Worker 进程不运行 FastAPI；用标准库 asyncio 流实现最小 HTTP/1.1 应答，
    供同 Docker 网络内的 Prometheus 抓取 Worker 内的 LLM 调用/token/成本指标。
    """

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
            request_line = request.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
            parts = request_line.split()
            method = parts[0].upper() if parts else ""
            target = parts[1].split("?", 1)[0] if len(parts) > 1 else ""
            if method in {"GET", "HEAD"} and target == "/metrics":
                status = "200 OK"
                content_type = "text/plain; version=0.0.4; charset=utf-8"
                body = registry.render().encode("utf-8")
            elif method in {"GET", "HEAD"} and target in {"/health/live", "/healthz"}:
                status = "200 OK"
                content_type = "application/json"
                body = b'{"status":"ok"}'
            else:
                status = "404 Not Found"
                content_type = "text/plain; charset=utf-8"
                body = b"not found\n"
            headers = (
                f"HTTP/1.1 {status}\r\n"
                f"Content-Type: {content_type}\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(headers if method == "HEAD" else headers + body)
            await writer.drain()
        except Exception:  # noqa: BLE001 - 单个抓取连接异常不终止 Worker 指标服务
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    return await asyncio.start_server(handle, host=host, port=port)


class JsonFormatter(logging.Formatter):
    """单行 JSON 日志格式器；附加字段通过 ``extra`` 传入。"""

    _RESERVED = {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "message",
        "taskName",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in self._RESERVED and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO", logger_name: str = "heritagelink") -> logging.Logger:
    """配置单行 JSON 结构化日志（幂等，可重复调用）。"""

    logger = logging.getLogger(logger_name)
    logger.setLevel(level)
    if not any(getattr(handler, "_heritagelink", False) for handler in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        handler._heritagelink = True  # type: ignore[attr-defined]
        logger.addHandler(handler)
    logger.propagate = False
    return logger
