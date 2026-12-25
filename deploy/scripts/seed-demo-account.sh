#!/usr/bin/env bash
# P4-12/P4-13 运维预建演示账号：生产短信网关未接入时，供服务器管理员预先创建可走密码登录的账号。
# 密码仅通过 exec 环境变量传入后端容器，由后端 hash_password（argon2id）哈希，不写入镜像、Git 或日志。
# 用法：bash deploy/scripts/seed-demo-account.sh --username <用户名> --password <密码> --role inheritor|buyer [--real-name <姓名或公司>] [--update-password] [--certify-inheritor]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

username=""
password=""
role=""
real_name=""
update_password="false"
certify_inheritor="false"

usage() {
  echo "用法：$0 --username <用户名> --password <密码> --role inheritor|buyer [--real-name <姓名或公司>] [--update-password] [--certify-inheritor]" >&2
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --username)
      [[ $# -ge 2 ]] || usage
      username="$2"
      shift 2
      ;;
    --password)
      [[ $# -ge 2 ]] || usage
      password="$2"
      shift 2
      ;;
    --role)
      [[ $# -ge 2 ]] || usage
      role="$2"
      shift 2
      ;;
    --real-name)
      [[ $# -ge 2 ]] || usage
      real_name="$2"
      shift 2
      ;;
    --update-password)
      update_password="true"
      shift
      ;;
    --certify-inheritor)
      certify_inheritor="true"
      shift
      ;;
    -h | --help) usage ;;
    *) usage ;;
  esac
done

[[ "${username}" =~ ^[A-Za-z0-9_-]{3,50}$ ]] || die "用户名须为 3-50 位字母、数字、下划线或短横线"
[[ "${role}" == "inheritor" || "${role}" == "buyer" ]] || die "role 仅允许 inheritor 或 buyer"
(( ${#password} >= 10 && ${#password} <= 128 )) || die "密码长度须为 10-128 位"
[[ "${password}" != *[$'\n\r\t']* ]] || die "密码不得包含换行或制表符"

require_docker
export MODEL_PROFILE_ENABLED="${MODEL_PROFILE_ENABLED:-false}"

compose_cmd exec -T \
  -e DEMO_SEED_USERNAME="${username}" \
  -e DEMO_SEED_PASSWORD="${password}" \
  -e DEMO_SEED_ROLE="${role}" \
  -e DEMO_SEED_REAL_NAME="${real_name}" \
  -e DEMO_SEED_UPDATE_PASSWORD="${update_password}" \
  -e DEMO_SEED_CERTIFY_INHERITOR="${certify_inheritor}" \
  backend python - <<'PY'
import json
import os

import psycopg
from app.core.security import hash_password

username = os.environ["DEMO_SEED_USERNAME"]
password = os.environ["DEMO_SEED_PASSWORD"]
role = os.environ["DEMO_SEED_ROLE"]
real_name = os.environ["DEMO_SEED_REAL_NAME"].strip()
update_password = os.environ.get("DEMO_SEED_UPDATE_PASSWORD") == "true"
certify_inheritor = os.environ.get("DEMO_SEED_CERTIFY_INHERITOR") == "true"
dsn = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1)
password_hash = hash_password(password)

with psycopg.connect(dsn) as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM users WHERE username = %s FOR UPDATE", (username,))
        row = cur.fetchone()
        certified_updated = False
        if row is not None:
            user_id = row[0]
            if certify_inheritor and role == "inheritor":
                cur.execute(
                    """
                    INSERT INTO inheritor_profiles (user_id, real_name, cert_status, is_certified, created_at, updated_at)
                    VALUES (%s, %s, 'verified', true, now(), now())
                    ON CONFLICT (user_id) DO UPDATE SET cert_status = 'verified', is_certified = true, updated_at = now()
                    """,
                    (user_id, real_name or username),
                )
                certified_updated = True
        if row is not None and not update_password:
            status = "exists_certified" if certified_updated else "exists"
            print(json.dumps({"status": status, "username": username, "role": role}, ensure_ascii=False))
        else:
            if row is None:
                cur.execute(
                    """
                    INSERT INTO users (username, password_hash, role, is_verified, is_active, created_at, updated_at)
                    VALUES (%s, %s, %s, true, true, now(), now())
                    RETURNING id
                    """,
                    (username, password_hash, role),
                )
                user_id = cur.fetchone()[0]
                if role == "inheritor":
                    cur.execute(
                        """
                        INSERT INTO inheritor_profiles (user_id, real_name, cert_status, is_certified, created_at, updated_at)
                        VALUES (%s, %s, 'verified', true, now(), now())
                        """,
                        (user_id, real_name or username),
                    )
                else:
                    cur.execute(
                        "INSERT INTO buyer_profiles (user_id, company_name, created_at, updated_at) VALUES (%s, %s, now(), now())",
                        (user_id, real_name or None),
                    )
                print(json.dumps({"status": "created", "username": username, "role": role}, ensure_ascii=False))
            else:
                cur.execute(
                    "UPDATE users SET password_hash = %s, updated_at = now() WHERE id = %s",
                    (password_hash, row[0]),
                )
                print(json.dumps({"status": "password_updated", "username": username, "role": role}, ensure_ascii=False))
PY
