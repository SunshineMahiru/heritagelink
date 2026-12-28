#!/usr/bin/env python3
"""幂等导入市场行情种子到生产 ``market_seed_data``（保留 ``price_basis`` 口径）。

默认 dry-run 只校验文件格式与打印计数；传 ``--apply`` 才在单事务内清空并重插目标文件中的全部样本，
重复执行结果完全一致（不会产生重复行）。运行前自动核对数据库外键表（craft_types/craft_sub_types/style_tags）。

用法（在含 psycopg 的后端容器内执行）：
  python import_market_seed.py --input /path/market_seed_data_v4_2026-12-28.jsonl
  python import_market_seed.py --input /path/market_seed_data_v4_2026-12-28.jsonl --apply
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = REPO / "data/seed/market_seed_data_v4_2026-12-28.jsonl"
VALID_CHANNELS = {"ecommerce", "auction", "cultural_brand", "other"}
VALID_PRICE_BASIS = {"transaction", "unsold_starting_bid", "estimate"}


def _norm_dsn(raw: str) -> str:
    return raw.replace("postgresql+psycopg://", "postgresql://").replace("postgresql+asyncpg://", "postgresql://")


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        raw = json.loads(line)
        try:
            pmin = Decimal(str(raw["price_min"]))
            pmax = Decimal(str(raw["price_max"]))
        except (InvalidOperation, KeyError) as exc:
            raise ValueError(f"第 {lineno} 行价格非法：{exc}") from exc
        d_dead = date.fromisoformat(str(raw["data_deadline"]))
        d_col = date.fromisoformat(str(raw["collected_at"]))
        channel = str(raw["channel"])
        basis = str(raw.get("price_basis") or "transaction")
        if pmin < 0 or pmax < pmin:
            raise ValueError(f"第 {lineno} 行价格区间非法：{pmin}~{pmax}")
        if channel not in VALID_CHANNELS:
            raise ValueError(f"第 {lineno} 行 channel 非法：{channel}")
        if basis not in VALID_PRICE_BASIS:
            raise ValueError(f"第 {lineno} 行 price_basis 非法：{basis}")
        if d_dead > d_col:
            raise ValueError(f"第 {lineno} 行违反 data_deadline <= collected_at")
        rows.append(
            {
                "craft_type": str(raw["craft_type"]),
                "sub_type": str(raw["sub_type"]),
                "style_tag": raw.get("style_tag") or None,
                "price_min": pmin,
                "price_max": pmax,
                "channel": channel,
                "source_url": str(raw["source_url"]),
                "collected_at": d_col,
                "data_deadline": d_dead,
                "price_basis": basis,
            }
        )
    if not rows:
        raise ValueError("输入文件没有任何种子行")
    return rows


def summarize(rows: list[dict]) -> dict:
    by_sub = Counter(r["sub_type"] for r in rows)
    sold_sub = Counter(r["sub_type"] for r in rows if r["price_basis"] == "transaction")
    unsold_sub = Counter(r["sub_type"] for r in rows if r["price_basis"] == "unsold_starting_bid")
    subs = sorted(by_sub)
    return {
        "total": len(rows),
        "by_basis": dict(sorted(Counter(r["price_basis"] for r in rows).items())),
        "by_sub_type": {s: {"total": by_sub[s], "n_sold": sold_sub[s], "n_unsold": unsold_sub[s]} for s in subs},
    }


def apply_rows(rows: list[dict], dsn: str) -> dict:
    import psycopg

    with psycopg.connect(_norm_dsn(dsn)) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT code FROM craft_types")
            crafts = {r[0] for r in cur.fetchall()}
            cur.execute("SELECT craft_code, code FROM craft_sub_types")
            subs = {(r[0], r[1]) for r in cur.fetchall()}
            cur.execute("SELECT craft_code, code FROM style_tags")
            styles = {(r[0], r[1]) for r in cur.fetchall()}
            bad = []
            for i, r in enumerate(rows, start=1):
                if r["craft_type"] not in crafts:
                    bad.append(f"row{i}:craft={r['craft_type']}")
                if (r["craft_type"], r["sub_type"]) not in subs:
                    bad.append(f"row{i}:sub={r['craft_type']}/{r['sub_type']}")
                if r["style_tag"] is not None and (r["craft_type"], r["style_tag"]) not in styles:
                    bad.append(f"row{i}:style={r['craft_type']}/{r['style_tag']}")
            if bad:
                raise SystemExit("存在不符合数据库外键约束的种子字段，已中止且未写库：" + "; ".join(bad[:20]))

            cur.execute("DELETE FROM market_seed_data")
            cur.executemany(
                "INSERT INTO market_seed_data "
                "(craft_type, sub_type, style_tag, price_min, price_max, channel, "
                "source_url, collected_at, data_deadline, price_basis) "
                "VALUES (%(craft_type)s, %(sub_type)s, %(style_tag)s, %(price_min)s, %(price_max)s, %(channel)s, "
                "%(source_url)s, %(collected_at)s, %(data_deadline)s, %(price_basis)s)",
                rows,
            )
            cur.execute(
                "SELECT sub_type, count(*), "
                "count(*) FILTER (WHERE price_basis = 'transaction'), "
                "count(*) FILTER (WHERE price_basis = 'unsold_starting_bid') "
                "FROM market_seed_data GROUP BY sub_type ORDER BY sub_type"
            )
            db_counts = {r[0]: {"total": r[1], "n_sold": r[2], "n_unsold": r[3]} for r in cur.fetchall()}
            cur.execute("SELECT count(*) FROM market_seed_data")
            db_total = cur.fetchone()[0]
        conn.commit()
    return {"committed": True, "db_total": db_total, "db_by_sub_type": db_counts}


def main() -> None:
    parser = argparse.ArgumentParser(description="导入市场种子 JSONL 到 market_seed_data（默认 dry-run）")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    parser.add_argument("--apply", action="store_true", help="真正写入数据库（单事务清空重插）")
    args = parser.parse_args()
    rows = load_rows(args.input)
    result: dict = {
        "input": args.input.name,
        "applied": bool(args.apply),
        "preview": summarize(rows),
    }
    if args.apply:
        if not args.database_url:
            raise SystemExit("缺少 --database-url 或 DATABASE_URL 环境变量")
        result["database"] = apply_rows(rows, args.database_url)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
