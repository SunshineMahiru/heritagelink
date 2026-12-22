"""P4-05 模型调用打桩：本地 OpenAI 兼容 Chat Completions Mock 服务（仅用于性能测试）。

用途：
- 将后端大模型网关的 ``LLM_BASE_URL`` 指向本服务（如 ``http://127.0.0.1:18080/v1``），
  使 P4-05 性能测试只测量内部链路耗时，不依赖外部模型网络、免费层限流或真实费用。
- 支持固定延迟与失败率注入，用于观察网关超时/重试/降级路径。
- 仅使用标准库，不保存任何请求内容或密钥；不用于生产或真实模型效果验证。
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MockConfig:
    delay_ms: int = 50
    failure_rate: float = 0.0
    content: str = "mock response"


CONFIG = MockConfig()


class MockLLMHandler(BaseHTTPRequestHandler):
    server_version = "HeritageLinkMockLLM/1.0"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        if os.getenv("MOCK_LLM_VERBOSE") == "1":
            super().log_message(format, *args)

    def _send_json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        if self.path.rstrip("/") in ("/health", "/healthz"):
            self._send_json(200, {"status": "ok", "delay_ms": CONFIG.delay_ms})
            return
        self._send_json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send_json(404, {"error": {"message": "unsupported mock path"}})
            return

        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            request_body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": {"message": "invalid json"}})
            return

        if CONFIG.failure_rate > 0 and random.random() < CONFIG.failure_rate:
            self._send_json(503, {"error": {"message": "mock upstream unavailable"}})
            return

        if CONFIG.delay_ms > 0:
            time.sleep(CONFIG.delay_ms / 1000)

        self._send_json(
            200,
            {
                "id": f"chatcmpl-mock-{int(time.time() * 1000)}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": request_body.get("model", "mock-model"),
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": CONFIG.content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 80, "total_tokens": 130},
            },
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HeritageLink P4-05 mock LLM server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--delay-ms", type=int, default=int(os.getenv("MOCK_LLM_DELAY_MS", "50")))
    parser.add_argument("--failure-rate", type=float, default=float(os.getenv("MOCK_LLM_FAILURE_RATE", "0")))
    parser.add_argument("--content", default=os.getenv("MOCK_LLM_CONTENT", "mock response"))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    CONFIG.delay_ms = max(0, args.delay_ms)
    CONFIG.failure_rate = min(max(args.failure_rate, 0.0), 1.0)
    CONFIG.content = args.content
    server = ThreadingHTTPServer((args.host, args.port), MockLLMHandler)
    print(
        f"Mock LLM server listening on http://{args.host}:{args.port} "
        f"(POST /v1/chat/completions, delay_ms={CONFIG.delay_ms}, failure_rate={CONFIG.failure_rate})"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
