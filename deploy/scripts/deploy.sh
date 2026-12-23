#!/usr/bin/env bash
# P4-11 单机发布脚本：预部署备份 -> 拉取目标镜像 -> 迁移并更新服务 -> 健康与冒烟检查；失败时自动回滚到上一版本。
# 用法：bash deploy/scripts/deploy.sh --version <版本> --backend-image <ref> --worker-image <ref> --frontend-image <ref>
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

usage() {
  echo "用法：$0 --version <版本> --backend-image <ref> --worker-image <ref> --frontend-image <ref>" >&2
  exit 2
}

version=""
backend=""
worker=""
frontend=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      [[ $# -ge 2 ]] || usage
      version="$2"
      shift 2
      ;;
    --backend-image)
      [[ $# -ge 2 ]] || usage
      backend="$2"
      shift 2
      ;;
    --worker-image)
      [[ $# -ge 2 ]] || usage
      worker="$2"
      shift 2
      ;;
    --frontend-image)
      [[ $# -ge 2 ]] || usage
      frontend="$2"
      shift 2
      ;;
    -h | --help) usage ;;
    *)
      echo "未知参数：$1" >&2
      usage
      ;;
  esac
done

if [[ -z "${version}" || -z "${backend}" || -z "${worker}" || -z "${frontend}" ]]; then
  usage
fi
validate_version "${version}"
validate_image_ref "${backend}"
validate_image_ref "${worker}"
validate_image_ref "${frontend}"
require_docker

mkdir -p "${RELEASE_DIR}"
has_previous=0
if [[ -f "${CURRENT_RELEASE}" ]]; then
  cp -p "${CURRENT_RELEASE}" "${PREVIOUS_RELEASE}"
  chmod 600 "${PREVIOUS_RELEASE}"
  has_previous=1
fi

log "执行部署前 PostgreSQL 一致性备份"
bash "${SCRIPT_DIR}/backup.sh"

write_release_file "${CURRENT_RELEASE}" "${version}" "${backend}" "${worker}" "${frontend}"
load_release_file "${CURRENT_RELEASE}"

log "拉取目标镜像（版本 ${version}）"
compose_cmd pull backend worker nginx

auto_rollback() {
  local reason="$1"
  log "${reason}"
  if [[ "${has_previous}" != "1" ]]; then
    die "首次发布失败且无上一版本可回滚，请人工排查"
  fi
  log "尝试自动回滚到上一版本"
  load_release_file "${PREVIOUS_RELEASE}"
  if compose_cmd up -d --no-build --remove-orphans && wait_for_services 240 && bash "${SCRIPT_DIR}/smoke.sh"; then
    cp -p "${PREVIOUS_RELEASE}" "${CURRENT_RELEASE}"
    chmod 600 "${CURRENT_RELEASE}"
    die "发布失败，已自动回滚到上一版本（${RELEASE_VERSION:-unknown}）"
  fi
  die "发布失败，自动回滚后仍未通过检查，请人工介入"
}

log "启动/更新服务并等待健康检查"
if ! compose_cmd up -d --no-build --remove-orphans || ! wait_for_services 240; then
  auto_rollback "服务启动或健康检查失败"
fi
if ! bash "${SCRIPT_DIR}/smoke.sh"; then
  auto_rollback "冒烟检查失败"
fi

log "发布成功：版本 ${version}"
log "  BACKEND_IMAGE=${backend}"
log "  WORKER_IMAGE=${worker}"
log "  FRONTEND_IMAGE=${frontend}"
log "发布记录：${CURRENT_RELEASE}；上一版本：${PREVIOUS_RELEASE}"
