#!/usr/bin/env bash
# 部署脚本公共函数与路径约定，由 deploy/scripts 下其他脚本 source，不单独执行。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${ROOT_DIR}/docker-compose.yml"
ENV_FILE="${ROOT_DIR}/.env"
RELEASE_DIR="${ROOT_DIR}/deploy/releases"
BACKUP_DIR="${ROOT_DIR}/deploy/backups"
CURRENT_RELEASE="${RELEASE_DIR}/current.env"
PREVIOUS_RELEASE="${RELEASE_DIR}/previous.env"

log() {
  echo "[deploy] $*"
}

die() {
  echo "[deploy] 错误：$*" >&2
  exit 1
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "未找到命令 $1"
}

require_docker() {
  require_cmd docker
  docker info >/dev/null 2>&1 || die "Docker 守护进程不可用，请先启动 Docker"
  docker compose version >/dev/null 2>&1 || die "未找到 docker compose v2"
  [[ -f "${ENV_FILE}" ]] || die "缺少 ${ENV_FILE}，请先按 .env.example 准备并替换全部口令与密钥"
  [[ -f "${COMPOSE_FILE}" ]] || die "缺少 ${COMPOSE_FILE}"
}

validate_version() {
  local version="$1"
  [[ "${version}" =~ ^[A-Za-z0-9._-]{1,80}$ ]] || die "非法版本标识：${version}"
}

validate_image_ref() {
  local ref="$1"
  [[ "${ref}" =~ ^[A-Za-z0-9._/@:-]+$ && ${#ref} -le 300 ]] || die "非法镜像引用：${ref}"
}

# 读取 release 文件（仅允许 VERSION/BACKEND_IMAGE/WORKER_IMAGE/FRONTEND_IMAGE），并导出镜像变量供 compose 使用。
load_release_file() {
  local file="$1" line key val
  [[ -f "${file}" ]] || die "缺少发布环境文件：${file}"
  RELEASE_VERSION=""
  RELEASE_BACKEND_IMAGE=""
  RELEASE_WORKER_IMAGE=""
  RELEASE_FRONTEND_IMAGE=""
  while IFS= read -r line || [[ -n "${line}" ]]; do
    case "${line}" in
      "" | \#*) continue ;;
    esac
    key="${line%%=*}"
    val="${line#*=}"
    case "${key}" in
      VERSION)
        validate_version "${val}"
        RELEASE_VERSION="${val}"
        ;;
      BACKEND_IMAGE)
        validate_image_ref "${val}"
        RELEASE_BACKEND_IMAGE="${val}"
        ;;
      WORKER_IMAGE)
        validate_image_ref "${val}"
        RELEASE_WORKER_IMAGE="${val}"
        ;;
      FRONTEND_IMAGE)
        validate_image_ref "${val}"
        RELEASE_FRONTEND_IMAGE="${val}"
        ;;
      *) die "发布环境文件包含未知键 ${key}：${file}" ;;
    esac
  done <"${file}"
  if [[ -z "${RELEASE_BACKEND_IMAGE}" || -z "${RELEASE_WORKER_IMAGE}" || -z "${RELEASE_FRONTEND_IMAGE}" ]]; then
    die "发布环境文件缺少完整镜像引用：${file}"
  fi
  export BACKEND_IMAGE="${RELEASE_BACKEND_IMAGE}"
  export WORKER_IMAGE="${RELEASE_WORKER_IMAGE}"
  export FRONTEND_IMAGE="${RELEASE_FRONTEND_IMAGE}"
}

write_release_file() {
  local file="$1" version="$2" backend="$3" worker="$4" frontend="$5" tmp
  mkdir -p "${RELEASE_DIR}"
  tmp="$(mktemp "${RELEASE_DIR}/.release.XXXXXX")"
  {
    echo "# generated at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "VERSION=${version}"
    echo "BACKEND_IMAGE=${backend}"
    echo "WORKER_IMAGE=${worker}"
    echo "FRONTEND_IMAGE=${frontend}"
  } >"${tmp}"
  chmod 600 "${tmp}"
  mv "${tmp}" "${file}"
}

compose_cmd() {
  docker compose --project-directory "${ROOT_DIR}" -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" "$@"
}

# 等待核心服务就绪（健康检查为 healthy，无健康检查的为 running）。
# 不使用 compose up --wait：Compose v2/v5 会把正常退出（退出码 0）的一次性任务 migrate、minio-init 判为等待失败。
wait_for_services() {
  local timeout="${1:-240}" elapsed=0 pending svc cid status
  local services="nginx backend worker postgres redis minio"
  while :; do
    pending=""
    for svc in ${services}; do
      cid="$(compose_cmd ps -q "${svc}" 2>/dev/null | head -n 1)"
      if [[ -z "${cid}" ]]; then
        pending="${pending} ${svc}(未创建)"
        continue
      fi
      status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "${cid}" 2>/dev/null || echo unknown)"
      if [[ "${status}" != "healthy" && "${status}" != "running" ]]; then
        pending="${pending} ${svc}(${status})"
      fi
    done
    if [[ -z "${pending}" ]]; then
      return 0
    fi
    if (( elapsed >= timeout )); then
      echo "[deploy] 等待服务就绪超时（${timeout}s）：${pending}" >&2
      return 1
    fi
    sleep 3
    elapsed=$((elapsed + 3))
  done
}
