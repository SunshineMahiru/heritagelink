#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.dev.yml"

if ! command -v docker >/dev/null 2>&1; then
  echo "未找到 docker，请先安装 Docker Desktop 或 Docker Engine。" >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker 守护进程不可用，请先启动 Docker Desktop。" >&2
  exit 1
fi
if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  echo "未找到 docker compose，请安装 Docker Compose v2。" >&2
  exit 1
fi

"${COMPOSE[@]}" -f "$COMPOSE_FILE" up -d --wait postgres redis minio backend frontend
"${COMPOSE[@]}" -f "$COMPOSE_FILE" run --rm --no-deps minio-init
"${COMPOSE[@]}" -f "$COMPOSE_FILE" ps

echo "开发环境已启动："
echo "  前端      http://localhost:5173"
echo "  后端存活  http://localhost:8000/health/live"
echo "  MinIO API http://localhost:9000 控制台 http://localhost:9001"
