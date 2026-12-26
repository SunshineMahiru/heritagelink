# 模型推理镜像（P2-22 / P3-26）：独立 FastAPI，内部端口 8100；构建上下文为仓库根目录：
#   docker build -f deploy/docker/model-inference.Dockerfile -t heritagelink-model-inference:latest .
# 权重不进入镜像，由编排以只读方式挂载到 /models；未挂载或校验失败时 /health/ready 返回 503。
FROM python:3.12-slim

ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PYTORCH_CPU_INDEX_URL=https://download.pytorch.org/whl/cpu
ARG PYTORCH_TRUSTED_HOST=""
ARG APT_MIRROR=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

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

COPY model/requirements.txt ./model/requirements.txt
# Grad-CAM 与在线 ViT-B/16 风格向量需 torch 与 torchvision：同一 CPU 源联合解析版本（受限网络可用 PYTORCH_CPU_INDEX_URL/PYTORCH_TRUSTED_HOST 指向镜像）
RUN TRUSTED_HOST_ARG=""; \
    if [ -n "$PYTORCH_TRUSTED_HOST" ]; then TRUSTED_HOST_ARG="--trusted-host $PYTORCH_TRUSTED_HOST"; fi; \
    pip install --no-cache-dir $TRUSTED_HOST_ARG --index-url "$PYTORCH_CPU_INDEX_URL" torch torchvision \
    && pip install --no-cache-dir --index-url "$PIP_INDEX_URL" -r model/requirements.txt

COPY model ./model

RUN mkdir -p /models && chown -R app:app /app

USER app

EXPOSE 8100

HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/health/live', timeout=2)"]

CMD ["python", "-m", "model.inference"]
