"""Embedding 服务启动入口：``python -m model.embedding``（默认监听 ``0.0.0.0:8101``）。"""

from __future__ import annotations

import os

import uvicorn

from model.embedding.app import create_app


def main() -> None:  # pragma: no cover - 进程入口
    host = os.environ.get("EMBEDDING_HOST", "0.0.0.0")
    port = int(os.environ.get("EMBEDDING_PORT", "8101"))
    uvicorn.run(
        create_app(),
        host=host,
        port=port,
        log_level=os.environ.get("EMBEDDING_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":  # pragma: no cover
    main()
