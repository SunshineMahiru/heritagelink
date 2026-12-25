#!/usr/bin/env bash
# 生成自签名 TLS 证书到本地忽略目录（默认 deploy/secrets/tls），仅供联调/自测使用。
# 用法：bash deploy/scripts/generate-self-signed-cert.sh [输出目录] [域名或主机名]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

if [[ $# -gt 2 ]]; then
  echo "用法：$0 [输出目录] [域名或主机名]" >&2
  exit 2
fi

out_dir="${1:-${ROOT_DIR}/deploy/secrets/tls}"
domain="${2:-localhost}"
[[ "${domain}" =~ ^[A-Za-z0-9.-]+$ ]] || die "域名仅允许字母、数字、点与短横线"
require_cmd openssl

mkdir -p "${out_dir}"
chmod 700 "${out_dir}" 2>/dev/null || true
san="DNS:${domain},IP:127.0.0.1"
if [[ "${domain}" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  san="IP:${domain},IP:127.0.0.1"
fi
MSYS2_ARG_CONV_EXCL='/CN' openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "${out_dir}/privkey.pem" \
  -out "${out_dir}/fullchain.pem" \
  -days 365 -subj "/CN=${domain}" \
  -addext "subjectAltName=${san}" >/dev/null
# 证书为公开信息，需允许容器内非 root 进程（如推理服务 SSL_CERT_FILE）读取；私钥保持 600。
chmod 600 "${out_dir}/privkey.pem"
chmod 644 "${out_dir}/fullchain.pem"
log "自签名证书已写入 ${out_dir}（生产环境请替换为受信任 CA 证书）"
