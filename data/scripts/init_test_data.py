#!/usr/bin/env python3
"""测试数据初始化脚本（TD-01/TD-02/TD-03/TD-10，P4-01 测试数据需求清单 v0.7）。

在已执行 ``alembic upgrade head`` 的真实 PostgreSQL 数据库上创建：
- TD-01 传承人测试账号 ≥2（cert_status=verified，含 1 个用于跨用户越权对照）；
- TD-02 买家测试账号 ≥5（brand/platform/collector/designer/other 各 1）；
- TD-03 跨用户越权对照账号 ≥2（独立传承人 + 独立买家，不参与 TD-01/TD-02 业务）；
- TD-10 种子对接意向 ≥5（由 TD-02 买家向 TD-01 传承人已发布作品发起，pending）。

约束：密码仅在运行时由环境变量/参数传入并做 Argon2id 哈希后入库，脚本不回显、不写库外明文；
输出账号清单（不含密码）到 ``data/processed/test_data_accounts_<date>.json``，默认不入库。

用法（设置 DATABASE_URL 后）：
  DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/heritagelink \\
    python data/scripts/init_test_data.py --password-env TEST_DATA_PASSWORD
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from argon2 import PasswordHasher
from psycopg import connect

REPO = Path(__file__).resolve().parents[2]

INHERITORS = [
    # username, real_name, region, studio, years_exp, craft_types, sub_types, cert_level
    ("td_inheritor_ceramic", "测试传承人-陶瓷", "江西省景德镇市", "瓷韵工坊", 18, ["ceramic"], ["blue_and_white", "famille_rose"], "provincial"),
    ("td_inheritor_embroidery", "测试传承人-刺绣", "江苏省苏州市", "锦绣苑", 22, ["embroidery"], ["su_xiu", "xiang_xiu"], "national"),
]
CONTROL_INHERITOR = ("td_control_inheritor", "越权对照传承人", "浙江省杭州市", "对照工作室", 10, ["ceramic"], ["blue_and_white"], "municipal")
BUYERS = [
    ("td_buyer_brand", "品牌买手-青禾文创", "brand"),
    ("td_buyer_platform", "平台买手-东方好物", "platform"),
    ("td_buyer_collector", "收藏家买手-陈先生", "collector"),
    ("td_buyer_designer", "设计师买手-林小姐", "designer"),
    ("td_buyer_other", "其他买手-文旅机构", "other"),
]
CONTROL_BUYER = ("td_control_buyer", "越权对照买家", "collector")
WORKS = [
    ("青花缠枝莲纹梅瓶", "ceramic", "blue_and_white", 12000, 18000),
    ("粉彩九桃天球瓶", "ceramic", "famille_rose", 20000, 32000),
]
INTERESTED = ["ceramic", "embroidery"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""), help="PostgreSQL DSN（postgresql+psycopg://... 或 postgresql://...）")
    ap.add_argument("--password-env", default="TEST_DATA_PASSWORD", help="保存测试账号初始密码的环境变量名")
    ap.add_argument("--out", default="", help="账号清单输出路径（不含密码）")
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    password = os.environ.get(args.password_env, "")
    if not args.database_url:
        print("缺少 --database-url 或 DATABASE_URL", file=sys.stderr)
        return 2
    if len(password) < 10:
        print(f"环境变量 {args.password_env} 未设置或少于 10 位；拒绝写入弱口令", file=sys.stderr)
        return 2
    dsn = args.database_url.replace("postgresql+psycopg://", "postgresql://")
    ph = PasswordHasher()
    pwd_hash = ph.hash(password)
    out = Path(args.out) if args.out else REPO / f"data/processed/test_data_accounts_{args.date}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    accounts: dict = {"generated_at": args.date, "note": "仅记录账号标识与 ID，密码由运行环境变量提供，不落盘", "td01_inheritors": [], "td02_buyers": [], "td03_control": [], "td10_intents": []}

    with connect(dsn, autocommit=False) as conn, conn.cursor() as cur:
        def upsert_user(username: str, email: str, role: str) -> int:
            cur.execute("SELECT id FROM users WHERE username=%s", (username,))
            row = cur.fetchone()
            if row:
                return row[0]
            cur.execute(
                "INSERT INTO users (username, email, password_hash, role, is_active, is_verified) VALUES (%s, %s, %s, %s, TRUE, TRUE) RETURNING id",
                (username, email, pwd_hash, role),
            )
            return cur.fetchone()[0]

        def upsert_inheritor(spec: tuple) -> tuple[int, int]:
            username, real_name, region, studio, years, crafts, subs, level = spec
            uid = upsert_user(username, f"{username}@example.test", "inheritor")
            cur.execute("SELECT id FROM inheritor_profiles WHERE user_id=%s", (uid,))
            row = cur.fetchone()
            if row:
                return uid, row[0]
            cur.execute(
                """INSERT INTO inheritor_profiles (user_id, real_name, craft_types, sub_types, region, studio_name, years_exp, cert_status, is_certified, cert_level)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, 'verified', TRUE, %s) RETURNING id""",
                (uid, real_name, crafts, subs, region, studio, years, level),
            )
            return uid, cur.fetchone()[0]

        def upsert_buyer(spec: tuple) -> tuple[int, int]:
            username, company, btype = spec
            uid = upsert_user(username, f"{username}@example.test", "buyer")
            cur.execute("SELECT id FROM buyer_profiles WHERE user_id=%s", (uid,))
            row = cur.fetchone()
            if row:
                return uid, row[0]
            cur.execute(
                """INSERT INTO buyer_profiles (user_id, company_name, buyer_type, interested_crafts, budget_min, budget_max)
                   VALUES (%s, %s, %s, %s, 5000, 50000) RETURNING id""",
                (uid, company, btype, INTERESTED),
            )
            return uid, cur.fetchone()[0]

        inheritors = []
        for spec in INHERITORS:
            uid, pid = upsert_inheritor(spec)
            inheritors.append((pid, uid, spec[0]))
            accounts["td01_inheritors"].append({"username": spec[0], "user_id": uid, "inheritor_id": pid, "role": "inheritor"})
        cu, cp = upsert_inheritor(CONTROL_INHERITOR)
        accounts["td03_control"].append({"username": CONTROL_INHERITOR[0], "user_id": cu, "inheritor_id": cp, "role": "inheritor"})

        buyers = []
        for spec in BUYERS:
            uid, pid = upsert_buyer(spec)
            buyers.append((pid, uid, spec[0]))
            accounts["td02_buyers"].append({"username": spec[0], "user_id": uid, "buyer_id": pid, "role": "buyer"})
        cub, cbp = upsert_buyer(CONTROL_BUYER)
        accounts["td03_control"].append({"username": CONTROL_BUYER[0], "user_id": cub, "buyer_id": cbp, "role": "buyer"})

        works = []
        primary_inh_pid, primary_inh_uid, _ = inheritors[0]
        for title, craft, sub, pmin, pmax in WORKS:
            cur.execute("SELECT id FROM works WHERE inheritor_id=%s AND title=%s", (primary_inh_pid, title))
            row = cur.fetchone()
            if row:
                wid = row[0]
            else:
                cur.execute(
                    """INSERT INTO works (inheritor_id, title, description, craft_type, sub_type, style_tags, status, review_status, price_min, price_max, published_at)
                       VALUES (%s, %s, %s, %s, %s, '{}', 'published', 'approved', %s, %s, now()) RETURNING id""",
                    (primary_inh_pid, title, f"测试数据（{args.date} 初始化，仅用于课程测试）", craft, sub, pmin, pmax),
                )
                wid = cur.fetchone()[0]
            works.append((wid, primary_inh_pid, title))
        # 每个买家向至少一件作品发起一条意向 → 5 条
        for i, (b_pid, b_uid, b_user) in enumerate(buyers):
            wid, inh_pid, title = works[i % len(works)]
            cur.execute("SELECT id FROM connection_intentions WHERE work_id=%s AND buyer_id=%s", (wid, b_pid))
            row = cur.fetchone()
            if row:
                iid = row[0]
            else:
                cur.execute(
                    """INSERT INTO connection_intentions (work_id, buyer_id, inheritor_id, message, contact_method, contact_value, quantity, intended_price, status)
                       VALUES (%s, %s, %s, %s, 'email', %s, %s, %s, 'pending') RETURNING id""",
                    (wid, b_pid, inh_pid, f"测试意向：希望定制/采购《{title}》（TD-10）", f"{b_user}@example.test", 1 + (i % 3), 10000 + i * 2000),
                )
                iid = cur.fetchone()[0]
            accounts["td10_intents"].append({"intent_id": iid, "work_id": wid, "work_title": title, "buyer_username": b_user})

        accounts["counts"] = {
            "td01_inheritors": len(accounts["td01_inheritors"]),
            "td02_buyers": len(accounts["td02_buyers"]),
            "td03_control": len(accounts["td03_control"]),
            "td10_intents": len(accounts["td10_intents"]),
        }
        # 自检：约束与数量
        assert accounts["counts"]["td01_inheritors"] >= 2
        assert accounts["counts"]["td02_buyers"] >= 5
        assert accounts["counts"]["td03_control"] >= 2
        assert accounts["counts"]["td10_intents"] >= 5
        conn.commit()

    out.write_text(json.dumps(accounts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(accounts["counts"], ensure_ascii=False))
    print(f"账号清单已写入 {out}（不含密码）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
