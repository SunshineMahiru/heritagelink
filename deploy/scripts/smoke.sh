#!/usr/bin/env bash
# P4-11 冒烟检查：Nginx /healthz、后端 /health/live、/health/ready、/metrics 与关键服务运行状态。
# 用法：bash deploy/scripts/smoke.sh
# 可用环境变量 SMOKE_BASE_URL 覆盖入口地址（默认 http://127.0.0.1[:HTTP_PORT]）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

if [[ $# -gt 0 ]]; then
  echo "用法：$0" >&2
  exit 2
fi

require_docker
require_cmd curl
if [[ -z "${BACKEND_IMAGE:-}" && -f "${CURRENT_RELEASE}" ]]; then
  load_release_file "${CURRENT_RELEASE}"
fi

base_url="${SMOKE_BASE_URL:-http://127.0.0.1}"
if [[ -z "${SMOKE_BASE_URL:-}" ]]; then
  http_port="$(grep -E '^HTTP_PORT=' "${ENV_FILE}" | tail -n 1 | cut -d= -f2- || true)"
  if [[ "${http_port}" =~ ^[0-9]{1,5}$ && "${http_port}" != "80" ]]; then
    base_url="http://127.0.0.1:${http_port}"
  fi
fi

log "检查 Nginx 健康端点 ${base_url}/healthz"
body="$(curl -fsS --max-time 10 "${base_url}/healthz" | tr -d '\r')"
[[ "${body}" = "ok" ]] || die "/healthz 返回异常：${body}"

log "检查后端健康端点与指标（backend 容器内）"
compose_cmd exec -T backend python - <<'PY'
import json
import urllib.request

for path, expect_json in (("/health/live", False), ("/health/ready", True), ("/metrics", False)):
    with urllib.request.urlopen(f"http://127.0.0.1:8000{path}", timeout=5) as resp:
        body = resp.read(512).decode("utf-8", "replace")
        if resp.status != 200:
            raise SystemExit(f"{path} 状态码异常：{resp.status}")
        if expect_json and json.loads(body).get("status") != "ok":
            raise SystemExit(f"/health/ready 未就绪：{body}")
        print(f"ok {path} {resp.status}")
PY

for service in nginx backend worker postgres redis minio; do
  compose_cmd ps --status running --services | grep -qx "${service}" || die "服务未运行：${service}"
done
log "冒烟检查通过"
