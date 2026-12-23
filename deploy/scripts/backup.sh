#!/usr/bin/env bash
# P4-11 部署前 PostgreSQL 一致性备份：使用 pg_dump 自定义格式，并生成 SHA-256 校验文件。
# 用法：bash deploy/scripts/backup.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

if [[ $# -gt 0 ]]; then
  echo "用法：$0" >&2
  exit 2
fi

require_docker
if [[ -z "${BACKEND_IMAGE:-}" && -f "${CURRENT_RELEASE}" ]]; then
  load_release_file "${CURRENT_RELEASE}"
fi

mkdir -p "${BACKUP_DIR}"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
out="${BACKUP_DIR}/heritagelink-postgres-${stamp}.dump"
tmp="${out}.partial"

log "导出 PostgreSQL：${out}"
if ! compose_cmd exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' >"${tmp}"; then
  rm -f "${tmp}"
  die "pg_dump 执行失败（postgres 服务是否运行？）"
fi
if [[ ! -s "${tmp}" ]]; then
  rm -f "${tmp}"
  die "备份文件为空"
fi
mv "${tmp}" "${out}"
chmod 600 "${out}"

require_cmd sha256sum
hash="$(sha256sum "${out}" | awk '{print $1}')"
printf '%s  %s\n' "${hash}" "$(basename "${out}")" >"${out}.sha256"
chmod 600 "${out}.sha256"
log "备份完成：$(basename "${out}")（sha256=${hash}）"
