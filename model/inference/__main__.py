"""模型推理服务启动入口：``python -m model.inference``（默认监听 ``0.0.0.0:8100``）。"""

from __future__ import annotations

import os

import uvicorn

from model.inference.app import create_app


def main() -> None:  # pragma: no cover - 进程入口
    host = os.environ.get("INFERENCE_HOST", "0.0.0.0")
    port = int(os.environ.get("INFERENCE_PORT", "8100"))
    uvicorn.run(
        create_app(),
        host=host,
        port=port,
        log_level=os.environ.get("INFERENCE_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":  # pragma: no cover
    main()
