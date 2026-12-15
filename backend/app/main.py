"""FastAPI 应用入口（最小可运行骨架）。"""

from fastapi import FastAPI

app = FastAPI(title="HeritageLink API", version="0.1.0")


@app.get("/health/live")
def health_live() -> dict[str, str]:
    """存活探针：进程可响应即返回 ok。"""
    return {"status": "ok"}
