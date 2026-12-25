#!/usr/bin/env bash
# P4-11 单机发布脚本：预部署备份 -> 拉取目标镜像 -> 迁移并更新服务 -> 健康与冒烟检查；失败时自动回滚到上一版本。
# 基础用法：bash deploy/scripts/deploy.sh --version <版本> --backend-image <ref> --worker-image <ref> --frontend-image <ref>
# 模型发布：追加 --enable-model-profile --model-inference-image <ref> --model-embedding-image <ref>
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

usage() {
  echo "用法：$0 --version <版本> --backend-image <ref> --worker-image <ref> --frontend-image <ref> [--enable-model-profile --model-inference-image <ref> --model-embedding-image <ref>] [--no-pull]" >&2
  exit 2
}

version=""
backend=""
worker=""
frontend=""
model_inference=""
model_embedding=""
enable_model_profile="false"
skip_pull="false"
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
    --enable-model-profile)
      enable_model_profile="true"
      shift
      ;;
    --no-pull)
      skip_pull="true"
      shift
      ;;
    --model-inference-image)
      [[ $# -ge 2 ]] || usage
      model_inference="$2"
      shift 2
      ;;
    --model-embedding-image)
      [[ $# -ge 2 ]] || usage
      model_embedding="$2"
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
if [[ "${enable_model_profile}" == "true" && ( -z "${model_inference}" || -z "${model_embedding}" ) ]]; then
  echo "--enable-model-profile 需要同时指定 --model-inference-image 与 --model-embedding-image（不回退 latest）" >&2
  usage
fi
if [[ "${enable_model_profile}" == "false" && ( -n "${model_inference}" || -n "${model_embedding}" ) ]]; then
  echo "指定模型镜像参数时必须同时传入 --enable-model-profile" >&2
  usage
fi
validate_version "${version}"
validate_image_ref "${backend}"
validate_image_ref "${worker}"
validate_image_ref "${frontend}"
if [[ -n "${model_inference}" ]]; then
  validate_image_ref "${model_inference}"
fi
if [[ -n "${model_embedding}" ]]; then
  validate_image_ref "${model_embedding}"
fi
require_docker

export MODEL_PROFILE_ENABLED="${enable_model_profile}"
mkdir -p "${RELEASE_DIR}"
has_previous=0
if [[ -f "${CURRENT_RELEASE}" ]]; then
  cp -p "${CURRENT_RELEASE}" "${PREVIOUS_RELEASE}"
  chmod 600 "${PREVIOUS_RELEASE}"
  has_previous=1
fi

if [[ "${has_previous}" != "1" ]]; then
  log "首次发布：先启动 PostgreSQL 并等待 healthy 再执行一致性备份"
  ensure_postgres_for_initial_backup 120 || die "首次发布前 PostgreSQL 未就绪"
fi

log "执行部署前 PostgreSQL 一致性备份"
bash "${SCRIPT_DIR}/backup.sh"

write_release_file "${CURRENT_RELEASE}" "${version}" "${backend}" "${worker}" "${frontend}" \
  "${enable_model_profile}" "${model_inference}" "${model_embedding}"
load_release_file "${CURRENT_RELEASE}"

pull_services=(backend worker nginx)
if [[ "${MODEL_PROFILE_ENABLED}" == "true" ]]; then
  pull_services+=(model-inference model-embedding)
fi

auto_rollback() {
  local reason="$1"
  log "${reason}"
  if [[ "${has_previous}" != "1" ]]; then
    # 首次发布尚未形成可用基线；清理本次写入的失败记录，避免下次误当“上一可用版本”回滚。
    rm -f "${CURRENT_RELEASE}"
    die "首次发布失败且无上一版本可回滚，已清除失败的 current.env，请人工排查"
  fi
  log "尝试自动回滚到上一版本"
  load_release_file "${PREVIOUS_RELEASE}"
  if up_release_services && wait_for_services 240 && bash "${SCRIPT_DIR}/smoke.sh"; then
    cp -p "${PREVIOUS_RELEASE}" "${CURRENT_RELEASE}"
    chmod 600 "${CURRENT_RELEASE}"
    die "发布失败，已自动回滚到上一版本（${RELEASE_VERSION:-unknown}）"
  fi
  if [[ -f "${CURRENT_RELEASE}" ]]; then
    cp -p "${CURRENT_RELEASE}" "${RELEASE_DIR}/failed.env"
    chmod 600 "${RELEASE_DIR}/failed.env"
  fi
  cp -p "${PREVIOUS_RELEASE}" "${CURRENT_RELEASE}"
  chmod 600 "${CURRENT_RELEASE}"
  die "发布失败且自动回滚未通过检查；失败版本已转存 failed.env，current.env 已恢复为上一版本记录，请人工核查服务状态"
}

if [[ "${skip_pull}" == "true" ]]; then
  log "按 --no-pull 跳过镜像拉取，使用本机已构建镜像"
else
  log "拉取目标镜像（版本 ${version}）"
  if ! compose_cmd pull "${pull_services[@]}"; then
    auto_rollback "拉取目标镜像失败"
  fi
fi

log "启动/更新服务并等待健康检查"
if ! up_release_services || ! wait_for_services 240; then
  auto_rollback "服务启动或健康检查失败"
fi
if ! bash "${SCRIPT_DIR}/smoke.sh"; then
  auto_rollback "冒烟检查失败"
fi

log "发布成功：版本 ${version}"
log "  BACKEND_IMAGE=${backend}"
log "  WORKER_IMAGE=${worker}"
log "  FRONTEND_IMAGE=${frontend}"
log "  MODEL_PROFILE_ENABLED=${MODEL_PROFILE_ENABLED}"
if [[ "${MODEL_PROFILE_ENABLED}" == "true" ]]; then
  log "  MODEL_INFERENCE_IMAGE=${model_inference}"
  log "  MODEL_EMBEDDING_IMAGE=${model_embedding}"
fi
log "发布记录：${CURRENT_RELEASE}；上一版本：${PREVIOUS_RELEASE}"
