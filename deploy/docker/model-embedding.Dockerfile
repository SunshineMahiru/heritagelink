# BGE Embedding 镜像（P2-11）：独立 FastAPI，内部端口 8101；构建上下文为仓库根目录：
#   docker build -f deploy/docker/model-embedding.Dockerfile -t heritagelink-model-embedding:latest .
# 模型默认 BAAI/bge-base-zh-v1.5，缓存写入容器 /models（建议挂载命名卷持久化）；首次启动按需下载模型。
FROM python:3.12-slim

ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PYTORCH_CPU_INDEX_URL=https://download.pytorch.org/whl/cpu
ARG PYTORCH_TRUSTED_HOST=""
ARG APT_MIRROR=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models

WORKDIR /app

RUN if [ -n "${APT_MIRROR}" ]; then \
        for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.sources /etc/apt/sources.list.d/*.list; do \
            if [ -f "$f" ]; then sed -i "s|http://deb.debian.org|${APT_MIRROR}|g; s|https://deb.debian.org|${APT_MIRROR}|g; s|http://security.debian.org|${APT_MIRROR}|g; s|https://security.debian.org|${APT_MIRROR}|g" "$f"; fi; \
        done; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --create-home --home-dir /home/app --shell /usr/sbin/nologin app

COPY model/requirements-embedding.txt ./model/requirements-embedding.txt
# PYTORCH_TRUSTED_HOST 仅用于内网/本地 HTTP 镜像源；默认空值保持官方 HTTPS 源行为不变
RUN TRUSTED_HOST_ARG=""; \
    if [ -n "$PYTORCH_TRUSTED_HOST" ]; then TRUSTED_HOST_ARG="--trusted-host $PYTORCH_TRUSTED_HOST"; fi; \
    pip install --no-cache-dir $TRUSTED_HOST_ARG --index-url "$PYTORCH_CPU_INDEX_URL" torch \
    && pip install --no-cache-dir --index-url "$PIP_INDEX_URL" -r model/requirements-embedding.txt

COPY model ./model

RUN mkdir -p /models && chown -R app:app /app /models

USER app

EXPOSE 8101

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8101/health/live', timeout=2)"]

CMD ["python", "-m", "model.embedding"]
