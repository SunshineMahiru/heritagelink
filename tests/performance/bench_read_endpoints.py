#!/usr/bin/env python3
"""核心读接口 P95 延迟与错误率基准（90+ P0-6；B 主责）。

只读访问生产/测试环境核心读接口，输出可复算 JSON（不打印/落盘 Token 与口令）：
- 登录一次获取 Access Token；
- 每个接口预热 2 次后采集 --samples 次延迟，计算 P50/P95/P99、均值、最大与错误率；
- 阈值按 90+ 清单：核心读接口 P95 ≤ 500ms、错误率 < 0.5%。

用法：
  HERITAGELINK_EVAL_PASSWORD=... python tests/performance/bench_read_endpoints.py \
    --base-url https://8.166.120.59 --username td_inheritor_ceramic \
    --samples 12 --out docs/testing/evidence/perf-read-2026-12-28/result.json --insecure
"""

from __future__ import annotations

import argparse
import json
import math
import os
import ssl
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ENDPOINTS = [
    ("knowledge_search_blue_and_white", "/api/v1/knowledge/search", {"query": "青花瓷分水技法", "top_k": 5}, True),
    ("knowledge_search_su_xiu", "/api/v1/knowledge/search", {"query": "苏绣 双面绣 针法", "top_k": 5}, True),
    ("market_trends_ceramic", "/api/v1/market/trends", {"craft_type": "ceramic", "time_range": "6m"}, True),
    ("works_mine", "/api/v1/works/mine", {"page": 1, "page_size": 10}, True),
    ("works_public_list", "/api/v1/works", {"page": 1, "page_size": 10}, False),
]


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(ratio * len(ordered)) - 1))
    return round(ordered[index], 3)


def request(url: str, *, token: str | None = None, insecure: bool = False, timeout: int = 20) -> tuple[int, float, str]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    context = ssl._create_unverified_context() if insecure else None
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, context=context, timeout=timeout) as response:
            body = response.read()
            elapsed = (time.perf_counter() - started) * 1000
            return response.status, elapsed, body[:200].decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        elapsed = (time.perf_counter() - started) * 1000
        return exc.code, elapsed, exc.read()[:200].decode("utf-8", "ignore")
    except Exception as exc:  # noqa: BLE001
        elapsed = (time.perf_counter() - started) * 1000
        return -1, elapsed, f"{type(exc).__name__}: {exc}"[:160]


def login(base_url: str, username: str, password: str, insecure: bool) -> str:
    data = json.dumps({"identifier": username, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/v1/auth/login",
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    context = ssl._create_unverified_context() if insecure else None
    with urllib.request.urlopen(req, context=context, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    token = ((payload.get("data") or {}).get("access_token")) or ""
    if not token:
        raise RuntimeError("登录响应缺少 access_token")
    return token


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--password-env", default="HERITAGELINK_EVAL_PASSWORD")
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--out", required=True)
    parser.add_argument("--insecure", action="store_true")
    args = parser.parse_args()
    password = os.environ.get(args.password_env)
    if not password:
        raise SystemExit(f"缺少环境变量 {args.password_env}")
    token = login(args.base_url, args.username, password, args.insecure)

    results = []
    for name, path, params, need_auth in ENDPOINTS:
        url = args.base_url.rstrip("/") + path + "?" + urllib.parse.urlencode(params)
        for _ in range(2):  # 预热
            request(url, token=token if need_auth else None, insecure=args.insecure)
        latencies: list[float] = []
        errors = 0
        statuses: dict[str, int] = {}
        for _ in range(args.samples):
            status, elapsed, snippet = request(url, token=token if need_auth else None, insecure=args.insecure)
            latencies.append(elapsed)
            statuses[str(status)] = statuses.get(str(status), 0) + 1
            if status != 200:
                errors += 1
        results.append(
            {
                "name": name,
                "path": path,
                "samples": len(latencies),
                "errors": errors,
                "error_rate": round(errors / len(latencies), 4) if latencies else 1.0,
                "p50_ms": percentile(latencies, 0.50),
                "p95_ms": percentile(latencies, 0.95),
                "p99_ms": percentile(latencies, 0.99),
                "avg_ms": round(statistics.fmean(latencies), 3) if latencies else 0.0,
                "max_ms": round(max(latencies), 3) if latencies else 0.0,
                "statuses": statuses,
                "p95_pass_500ms": percentile(latencies, 0.95) <= 500.0,
                "error_rate_pass": (errors / len(latencies) if latencies else 1.0) < 0.005,
            }
        )
        time.sleep(0.2)

    summary = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "base_url": args.base_url,
        "samples_per_endpoint": args.samples,
        "thresholds": {"p95_ms_max": 500, "error_rate_max": 0.005},
        "endpoints": results,
        "all_p95_pass": all(item["p95_pass_500ms"] for item in results),
        "all_error_rate_pass": all(item["error_rate_pass"] for item in results),
        "max_p95_ms": max(item["p95_ms"] for item in results),
        "total_errors": sum(item["errors"] for item in results),
        "note": "只读基准；未携带任何 Token/口令到结果文件；只读接口不写业务数据。",
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes((json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(
        json.dumps(
            {
                "all_p95_pass": summary["all_p95_pass"],
                "all_error_rate_pass": summary["all_error_rate_pass"],
                "max_p95_ms": summary["max_p95_ms"],
                "total_errors": summary["total_errors"],
                "per_endpoint": {item["name"]: item["p95_ms"] for item in results},
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
