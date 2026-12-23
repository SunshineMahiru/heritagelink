#!/usr/bin/env bash
# P4-11 手动回滚：切回 deploy/releases/previous.env 记录的镜像版本，并重新执行健康与冒烟检查。
# 用法：bash deploy/scripts/rollback.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

if [[ $# -gt 0 ]]; then
  echo "用法：$0" >&2
  exit 2
fi

require_docker
load_release_file "${PREVIOUS_RELEASE}"
target_version="${RELEASE_VERSION:-unknown}"

log "回滚到上一版本（${target_version}）"
compose_cmd pull backend worker nginx
if ! compose_cmd up -d --no-build --remove-orphans || ! wait_for_services 240; then
  die "回滚启动服务失败，未修改 ${CURRENT_RELEASE}，请人工排查"
fi
if ! bash "${SCRIPT_DIR}/smoke.sh"; then
  die "回滚后冒烟检查失败，未修改 ${CURRENT_RELEASE}，请人工介入"
fi

if [[ -f "${CURRENT_RELEASE}" ]]; then
  cp -p "${CURRENT_RELEASE}" "${RELEASE_DIR}/failed.env"
  chmod 600 "${RELEASE_DIR}/failed.env"
fi
cp -p "${PREVIOUS_RELEASE}" "${CURRENT_RELEASE}"
chmod 600 "${CURRENT_RELEASE}"
log "回滚成功，当前版本：${target_version}"
