#!/usr/bin/env python3
"""知识检索离线/线上评测脚本（Hit@K、MRR 与逐条原始结果留档）。

用法：
  python scripts/eval_retrieval.py --base-url https://8.166.120.59 \
    --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD \
    --queries eval_queries.jsonl --out eval_retrieval_result.json --insecure

eval_queries.jsonl 每行：
  {"query": "青花瓷分水技法", "craft_type": "ceramic", "expected_doc_ids": [85, 143]}

说明：
- expected_doc_ids 按父文档 ID（items[].parent_doc_id）匹配，也兼容 doc_id 旧口径；
- 只读取生产检索接口，不写入业务数据；密码从环境变量读取，不落参数与日志。
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def compute_metrics(rows: list[dict[str, Any]], *, k: int = 5) -> dict[str, Any]:
    """按每条样本的返回文档序列计算 Hit@K 与 MRR。"""

    hits_at_k = 0
    mrr_sum = 0.0
    details: list[dict[str, Any]] = []
    for row in rows:
        expected = {str(item) for item in row.get("expected_doc_ids", [])}
        returned = [str(item) for item in row.get("returned_doc_ids", [])][:k]
        first_rank = next((index + 1 for index, item in enumerate(returned) if item in expected), None)
        hit = first_rank is not None
        if hit:
            hits_at_k += 1
            mrr_sum += 1.0 / first_rank
        details.append(
            {
                "query": row.get("query"),
                "hit": hit,
                "first_rank": first_rank,
                "returned_doc_ids": returned,
                "expected_doc_ids": sorted(expected),
                "degraded": row.get("degraded"),
                "search_mode": row.get("search_mode"),
            }
        )
    total = len(rows)
    return {
        "total": total,
        "k": k,
        "hit_at_k": round(hits_at_k / total, 4) if total else 0.0,
        "mrr": round(mrr_sum / total, 4) if total else 0.0,
        "details": details,
    }


def load_queries(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or not row.get("query") or not row.get("expected_doc_ids"):
            raise ValueError(f"第 {line_no} 行缺少 query 或 expected_doc_ids")
        rows.append(row)
    if not rows:
        raise ValueError("评测查询文件为空")
    return rows


def _request_json(url: str, *, method: str = "GET", body: dict[str, Any] | None = None,
                  headers: dict[str, str] | None = None, insecure: bool = False, timeout: int = 30) -> dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    context = ssl._create_unverified_context() if insecure else None
    try:
        with urllib.request.urlopen(request, context=context, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "ignore")
        raise RuntimeError(f"HTTP {exc.code}: {raw[:300]}") from exc


def evaluate_online(
    queries: list[dict[str, Any]],
    *,
    base_url: str,
    username: str,
    password: str,
    top_k: int,
    insecure: bool,
) -> dict[str, Any]:
    login = _request_json(
        base_url.rstrip("/") + "/api/v1/auth/login",
        method="POST",
        body={"identifier": username, "password": password},
        insecure=insecure,
    )
    token = ((login.get("data") or {}).get("access_token")) or ""
    if not token:
        raise RuntimeError("登录响应未包含 access_token")
    rows: list[dict[str, Any]] = []
    for row in queries:
        params = {"query": row["query"], "top_k": top_k}
        if row.get("craft_type"):
            params["craft_type"] = row["craft_type"]
        if row.get("sub_type"):
            params["sub_type"] = row["sub_type"]
        url = base_url.rstrip("/") + "/api/v1/knowledge/search?" + urllib.parse.urlencode(params)
        body = _request_json(url, headers={"Authorization": f"Bearer {token}"}, insecure=insecure)
        data = body.get("data") or {}
        items = data.get("items") or []
        returned_ids = []
        for item in items:
            returned_ids.append(str(item.get("parent_doc_id") or item.get("doc_id")))
        rows.append(
            {
                "query": row["query"],
                "expected_doc_ids": row["expected_doc_ids"],
                "returned_doc_ids": returned_ids,
                "degraded": data.get("degraded"),
                "search_mode": data.get("search_mode"),
            }
        )
    return compute_metrics(rows, k=top_k)


def main() -> int:
    parser = argparse.ArgumentParser(description="知识检索 Hit@K / MRR 评测")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--password-env", default="HERITAGELINK_EVAL_PASSWORD")
    parser.add_argument("--queries", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--insecure", action="store_true")
    args = parser.parse_args()
    password = os.environ.get(args.password_env)
    if not password:
        raise SystemExit(f"缺少环境变量 {args.password_env}")
    result = evaluate_online(
        load_queries(args.queries),
        base_url=args.base_url,
        username=args.username,
        password=password,
        top_k=args.top_k,
        insecure=args.insecure,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("total", "k", "hit_at_k", "mrr")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
