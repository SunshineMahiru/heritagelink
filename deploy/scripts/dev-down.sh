#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.dev.yml"

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  echo "未找到 docker compose，请安装 Docker Compose v2。" >&2
  exit 1
fi

"${COMPOSE[@]}" -f "$COMPOSE_FILE" down
echo "已停止开发环境容器；命名卷数据保留，如需清空请手动执行 docker compose -f docker-compose.dev.yml down -v。"
