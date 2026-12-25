# 后端镜像（P4-09）：FastAPI + Uvicorn。构建上下文为仓库根目录：
#   docker build -f deploy/docker/backend.Dockerfile -t heritagelink-backend:dev .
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

# 预建上传目录使新建的命名卷继承 app 属主（否则卷根目录为 root:root 755，uid 10001 无法写入）。
RUN mkdir -p /data/uploads && chown -R app:app /data/uploads

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]

# 不自动执行迁移：数据库迁移由部署步骤单独执行（alembic upgrade head）。
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
