#!/usr/bin/env python3
"""买家档案扩充初始化脚本（90+ P0-5：买家档案 ≥ 30，覆盖 5 类买家与预算区间）。

读取 `data/seed/buyer_profiles_expansion_2026-12-28.jsonl`（30 个档案：brand/platform/collector/designer/other 各 6），
在已迁移的真实 PostgreSQL 上幂等创建买家账号与 `buyer_profiles`；密码只从环境变量读取并用 Argon2id 哈希，
不落盘、不回显。已存在用户不改密码、只更新档案字段。

用法：
  DATABASE_URL=postgresql://user:pass@host:5432/db TEST_DATA_PASSWORD=... \
    python data/scripts/seed_buyer_profiles_expansion.py --date 2026-12-28
  本地无库仅校验输入：python data/scripts/seed_buyer_profiles_expansion.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "data/seed/buyer_profiles_expansion_2026-12-28.jsonl"
VALID_TYPES = {"brand", "platform", "collector", "designer", "other"}
VALID_CRAFTS = {"ceramic", "embroidery"}


def load_profiles() -> list[dict]:
    rows: list[dict] = []
    for line_no, line in enumerate(SEED.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("buyer_type") not in VALID_TYPES:
            raise SystemExit(f"第 {line_no} 行 buyer_type 非法：{row.get('buyer_type')}")
        crafts = row.get("interested_crafts") or []
        if not crafts or not set(crafts) <= VALID_CRAFTS:
            raise SystemExit(f"第 {line_no} 行 interested_crafts 非法：{crafts}")
        bmin, bmax = row.get("budget_min"), row.get("budget_max")
        if not isinstance(bmin, (int, float)) or not isinstance(bmax, (int, float)) or bmin < 0 or bmax < bmin:
            raise SystemExit(f"第 {line_no} 行预算区间非法：{bmin}~{bmax}")
        if not str(row.get("username") or "").startswith("td_buyer_"):
            raise SystemExit(f"第 {line_no} 行 username 应以 td_buyer_ 开头")
        rows.append(row)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    ap.add_argument("--password-env", default="TEST_DATA_PASSWORD")
    ap.add_argument("--date", default="2026-12-28")
    ap.add_argument("--dry-run", action="store_true", help="只校验种子文件并输出统计，不连接数据库")
    args = ap.parse_args()
    rows = load_profiles()
    if len(rows) < 30:
        raise SystemExit(f"扩充档案不足 30 个：{len(rows)}")
    if len({r["username"] for r in rows}) != len(rows):
        raise SystemExit("username 存在重复")
    summary = {
        "profiles": len(rows),
        "by_buyer_type": dict(sorted(Counter(r["buyer_type"] for r in rows).items())),
        "by_interested_crafts": dict(
            sorted(Counter("+".join(sorted(r["interested_crafts"])) for r in rows).items())
        ),
        "budget_min_range": [min(r["budget_min"] for r in rows), max(r["budget_min"] for r in rows)],
        "budget_max_range": [min(r["budget_max"] for r in rows), max(r["budget_max"] for r in rows)],
    }
    if args.dry_run:
        print(json.dumps({"dry_run": True, **summary}, ensure_ascii=False, indent=2))
        return 0
    if not args.database_url:
        print("缺少 --database-url 或 DATABASE_URL", file=sys.stderr)
        return 2
    password = os.environ.get(args.password_env, "")
    if len(password) < 10:
        print(f"环境变量 {args.password_env} 未设置或少于 10 位；拒绝写入弱口令", file=sys.stderr)
        return 2

    from argon2 import PasswordHasher
    from psycopg import connect

    dsn = args.database_url.replace("postgresql+psycopg://", "postgresql://")
    pwd_hash = PasswordHasher().hash(password)
    out = REPO / f"data/processed/test_data_buyers_expansion_{args.date}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    accounts: list[dict] = []
    with connect(dsn, autocommit=False) as conn, conn.cursor() as cur:
        for row in rows:
            cur.execute("SELECT id FROM users WHERE username=%s", (row["username"],))
            found = cur.fetchone()
            if found:
                uid = int(found[0])
            else:
                cur.execute(
                    "INSERT INTO users (username, email, password_hash, role, is_active, is_verified) "
                    "VALUES (%s, %s, %s, 'buyer', TRUE, TRUE) RETURNING id",
                    (row["username"], row["email"], pwd_hash),
                )
                uid = int(cur.fetchone()[0])
            cur.execute("SELECT id FROM buyer_profiles WHERE user_id=%s", (uid,))
            found_profile = cur.fetchone()
            if found_profile:
                pid = int(found_profile[0])
                cur.execute(
                    "UPDATE buyer_profiles SET company_name=%s, buyer_type=%s, interested_crafts=%s, "
                    "budget_min=%s, budget_max=%s, bio=%s, updated_at=now() WHERE id=%s",
                    (
                        row.get("company_name"),
                        row["buyer_type"],
                        row["interested_crafts"],
                        row["budget_min"],
                        row["budget_max"],
                        row.get("bio"),
                        pid,
                    ),
                )
            else:
                cur.execute(
                    "INSERT INTO buyer_profiles (user_id, company_name, buyer_type, interested_crafts, budget_min, budget_max, bio) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (
                        uid,
                        row.get("company_name"),
                        row["buyer_type"],
                        row["interested_crafts"],
                        row["budget_min"],
                        row["budget_max"],
                        row.get("bio"),
                    ),
                )
                pid = int(cur.fetchone()[0])
            accounts.append(
                {
                    "username": row["username"],
                    "user_id": uid,
                    "buyer_id": pid,
                    "buyer_type": row["buyer_type"],
                    "interested_crafts": row["interested_crafts"],
                    "budget": [row["budget_min"], row["budget_max"]],
                }
            )
        conn.commit()
    payload = {
        "generated_at": args.date,
        "note": "仅记录账号标识与 ID，密码由运行环境变量提供，不落盘",
        "counts": summary,
        "accounts": accounts,
    }
    out.write_bytes((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps({"seeded": len(accounts), "out": str(out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
