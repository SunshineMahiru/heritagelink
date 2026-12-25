# Worker 镜像（P4-09）：独立异步任务 Worker，不对外暴露 HTTP 端口。构建上下文为仓库根目录：
#   docker build -f deploy/docker/worker.Dockerfile -t heritagelink-worker:dev .
FROM python:3.12-slim

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app/backend

RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --create-home --home-dir /home/app --shell /usr/sbin/nologin app

COPY backend/pyproject.toml ./
COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./

RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" . && chown -R app:app /app

# 与 backend 共享同一上传命名卷时，保证新卷根目录属主为 uid 10001。
RUN mkdir -p /data/uploads && chown -R app:app /data/uploads

USER app

# Worker 状态以 PostgreSQL 为准，Redis Streams 仅负责唤醒；入口为 app.worker.runner。
CMD ["python", "-m", "app.worker.runner"]
