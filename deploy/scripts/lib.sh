#!/usr/bin/env bash
# 部署脚本公共函数与路径约定，由 deploy/scripts 下其他脚本 source，不单独执行。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${ROOT_DIR}/docker-compose.yml"
MODEL_COMPOSE_FILE="${ROOT_DIR}/docker-compose.model.yml"
TLS_COMPOSE_FILE="${ROOT_DIR}/docker-compose.tls.yml"
ENV_FILE="${ROOT_DIR}/.env"
RELEASE_DIR="${ROOT_DIR}/deploy/releases"
BACKUP_DIR="${ROOT_DIR}/deploy/backups"
CURRENT_RELEASE="${RELEASE_DIR}/current.env"
PREVIOUS_RELEASE="${RELEASE_DIR}/previous.env"
MODEL_PROFILE_ENABLED="${MODEL_PROFILE_ENABLED:-false}"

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

validate_model_profile_flag() {
  [[ "$1" == "true" || "$1" == "false" ]] || die "非法 MODEL_PROFILE_ENABLED：$1（仅允许 true/false）"
}

# 读取 release 文件并导出镜像与 profile 变量；兼容仅含三个业务镜像的旧格式。
load_release_file() {
  local file="$1" line key val
  [[ -f "${file}" ]] || die "缺少发布环境文件：${file}"
  RELEASE_VERSION=""
  RELEASE_BACKEND_IMAGE=""
  RELEASE_WORKER_IMAGE=""
  RELEASE_FRONTEND_IMAGE=""
  RELEASE_MODEL_PROFILE_ENABLED="false"
  RELEASE_MODEL_INFERENCE_IMAGE=""
  RELEASE_MODEL_EMBEDDING_IMAGE=""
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
      MODEL_PROFILE_ENABLED)
        validate_model_profile_flag "${val}"
        RELEASE_MODEL_PROFILE_ENABLED="${val}"
        ;;
      MODEL_INFERENCE_IMAGE)
        validate_image_ref "${val}"
        RELEASE_MODEL_INFERENCE_IMAGE="${val}"
        ;;
      MODEL_EMBEDDING_IMAGE)
        validate_image_ref "${val}"
        RELEASE_MODEL_EMBEDDING_IMAGE="${val}"
        ;;
      *) die "发布环境文件包含未知键 ${key}：${file}" ;;
    esac
  done <"${file}"
  if [[ -z "${RELEASE_BACKEND_IMAGE}" || -z "${RELEASE_WORKER_IMAGE}" || -z "${RELEASE_FRONTEND_IMAGE}" ]]; then
    die "发布环境文件缺少完整镜像引用：${file}"
  fi
  if [[ "${RELEASE_MODEL_PROFILE_ENABLED}" == "true" && ( -z "${RELEASE_MODEL_INFERENCE_IMAGE}" || -z "${RELEASE_MODEL_EMBEDDING_IMAGE}" ) ]]; then
    die "启用模型 profile 的发布记录缺少模型镜像引用：${file}"
  fi
  export BACKEND_IMAGE="${RELEASE_BACKEND_IMAGE}"
  export WORKER_IMAGE="${RELEASE_WORKER_IMAGE}"
  export FRONTEND_IMAGE="${RELEASE_FRONTEND_IMAGE}"
  export MODEL_PROFILE_ENABLED="${RELEASE_MODEL_PROFILE_ENABLED}"
  if [[ -n "${RELEASE_MODEL_INFERENCE_IMAGE}" ]]; then
    export MODEL_INFERENCE_IMAGE="${RELEASE_MODEL_INFERENCE_IMAGE}"
  else
    unset MODEL_INFERENCE_IMAGE
  fi
  if [[ -n "${RELEASE_MODEL_EMBEDDING_IMAGE}" ]]; then
    export MODEL_EMBEDDING_IMAGE="${RELEASE_MODEL_EMBEDDING_IMAGE}"
  else
    unset MODEL_EMBEDDING_IMAGE
  fi
}

write_release_file() {
  local file="$1" version="$2" backend="$3" worker="$4" frontend="$5"
  local model_enabled="${6:-false}" model_inference="${7:-}" model_embedding="${8:-}" tmp
  validate_model_profile_flag "${model_enabled}"
  if [[ "${model_enabled}" == "true" && ( -z "${model_inference}" || -z "${model_embedding}" ) ]]; then
    die "启用模型 profile 时必须指定 model-inference 与 model-embedding 镜像"
  fi
  if [[ -n "${model_inference}" ]]; then
    validate_image_ref "${model_inference}"
  fi
  if [[ -n "${model_embedding}" ]]; then
    validate_image_ref "${model_embedding}"
  fi
  mkdir -p "${RELEASE_DIR}"
  tmp="$(mktemp "${RELEASE_DIR}/.release.XXXXXX")"
  {
    echo "# generated at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "VERSION=${version}"
    echo "BACKEND_IMAGE=${backend}"
    echo "WORKER_IMAGE=${worker}"
    echo "FRONTEND_IMAGE=${frontend}"
    echo "MODEL_PROFILE_ENABLED=${model_enabled}"
    if [[ -n "${model_inference}" ]]; then
      echo "MODEL_INFERENCE_IMAGE=${model_inference}"
    fi
    if [[ -n "${model_embedding}" ]]; then
      echo "MODEL_EMBEDDING_IMAGE=${model_embedding}"
    fi
  } >"${tmp}"
  chmod 600 "${tmp}"
  mv "${tmp}" "${file}"
}

tls_enabled_flag() {
  local value="${TLS_ENABLED:-}"
  if [[ -z "${value}" && -f "${ENV_FILE}" ]]; then
    value="$(grep -E '^TLS_ENABLED=' "${ENV_FILE}" | tail -n 1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
  fi
  [[ "${value}" == "true" ]] && echo "true" || echo "false"
}

compose_cmd() {
  local args=(--project-directory "${ROOT_DIR}" -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}")
  if [[ "${MODEL_PROFILE_ENABLED:-false}" == "true" ]]; then
    [[ -f "${MODEL_COMPOSE_FILE}" ]] || die "缺少模型编排覆盖文件：${MODEL_COMPOSE_FILE}"
    args+=(-f "${MODEL_COMPOSE_FILE}" --profile model)
  fi
  if [[ "$(tls_enabled_flag)" == "true" ]]; then
    [[ -f "${TLS_COMPOSE_FILE}" ]] || die "缺少 TLS 编排覆盖文件：${TLS_COMPOSE_FILE}"
    args+=(-f "${TLS_COMPOSE_FILE}")
  fi
  docker compose "${args[@]}" "$@"
}

# Compose 的 --remove-orphans 不会清理因 profile 关闭而移出模型的容器，禁用模型时需显式移除这两个服务。
up_release_services() {
  if [[ "${MODEL_PROFILE_ENABLED:-false}" != "true" ]]; then
    local args=(--project-directory "${ROOT_DIR}" -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}")
    if [[ -f "${MODEL_COMPOSE_FILE}" ]]; then
      args+=(-f "${MODEL_COMPOSE_FILE}")
    fi
    if [[ "$(tls_enabled_flag)" == "true" ]]; then
      args+=(-f "${TLS_COMPOSE_FILE}")
    fi
    docker compose "${args[@]}" --profile model rm -fs --no-deps model-inference model-embedding
  fi
  compose_cmd up -d --no-build --remove-orphans
}

# 全新空机首次发布时 PostgreSQL 尚未运行；先启动并等待 healthy，确保部署前 pg_dump 备份真实可执行。
ensure_postgres_for_initial_backup() {
  compose_cmd up -d postgres
  local timeout="${1:-90}" elapsed=0 cid status
  while :; do
    cid="$(compose_cmd ps -q postgres 2>/dev/null | head -n 1)"
    status=""
    if [[ -n "${cid}" ]]; then
      status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "${cid}" 2>/dev/null || echo unknown)"
    fi
    if [[ "${status}" == "healthy" ]]; then
      return 0
    fi
    if (( elapsed >= timeout )); then
      echo "[deploy] 首次发布 PostgreSQL 初始化就绪超时（${timeout}s）：${status:-未创建}" >&2
      return 1
    fi
    sleep 3
    elapsed=$((elapsed + 3))
  done
}

# 等待核心服务就绪（健康检查为 healthy，无健康检查的为 running）。
# 模型容器健康检查为 /health/live，不检查权重就绪（/health/ready）。
# 不使用 compose up --wait：Compose v2/v5 会把正常退出（退出码 0）的一次性任务 migrate、minio-init 判为等待失败。
wait_for_services() {
  local timeout="${1:-240}" elapsed=0 pending svc cid status
  local services="nginx backend worker postgres redis minio"
  if [[ "${MODEL_PROFILE_ENABLED:-false}" == "true" ]]; then
    services="${services} model-inference model-embedding"
  fi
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
