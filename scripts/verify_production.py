#!/usr/bin/env python3
"""生产部署后只读验收脚本（不写业务数据，输出 JSON 证据）。

用法：
  python scripts/verify_production.py --base-url https://8.166.120.59 \
    --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD \
    --out production_verify_result.json --insecure

检查项：健康探针、登录、知识检索契约/多样性、市场趋势、买家匹配真实生成、会话接口。
默认只读；不会创建作品、分析任务或聊天会话。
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


def _request(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    insecure: bool = False,
    timeout: int = 30,
) -> tuple[int, str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    context = ssl._create_unverified_context() if insecure else None
    try:
        with urllib.request.urlopen(request, context=context, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "ignore")
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            return response.status, raw, parsed
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "ignore")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        return exc.code, raw, parsed
    except Exception as exc:  # noqa: BLE001
        return 0, f"{type(exc).__name__}: {exc}", None


def verify(base_url: str, *, username: str, password: str, insecure: bool) -> dict[str, Any]:
    base = base_url.rstrip("/")
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: str, data: Any = None) -> None:
        item: dict[str, Any] = {"name": name, "ok": ok, "detail": detail}
        if data is not None:
            item["data"] = data
        checks.append(item)

    # 公网 nginx 只代理 /api/ 与 /ws/，因此探针走 /api/v1/health/*；
    # 根路径 /health/* 仅后端容器直连使用（前端 SPA 端口会返回 index.html）。
    for path in ("/api/v1/health/live", "/api/v1/health/ready"):
        status, raw, parsed = _request(base + path, insecure=insecure)
        looks_json = isinstance(parsed, dict) and parsed.get("status") in {"ok", "unavailable"}
        expect_ok = path.endswith("/live") or (isinstance(parsed, dict) and parsed.get("status") == "ok")
        record(
            f"health{path}",
            status == 200 and looks_json and expect_ok,
            f"http={status} json={looks_json} sample={raw[:80]}",
        )

    status, _raw, login = _request(
        base + "/api/v1/auth/login",
        method="POST",
        body={"identifier": username, "password": password},
        insecure=insecure,
    )
    token = ((login or {}).get("data") or {}).get("access_token") if isinstance(login, dict) else None
    record("login", status == 200 and bool(token), f"http={status} token={bool(token)}")
    if not token:
        return {"passed": False, "checks": checks}
    auth = {"Authorization": f"Bearer {token}"}

    status, _raw, me = _request(base + "/api/v1/auth/me", headers=auth, insecure=insecure)
    record("auth/me", status == 200 and isinstance((me or {}).get("data"), dict), f"http={status}")

    query = urllib.parse.urlencode({"query": "青花瓷分水技法", "craft_type": "ceramic", "top_k": 5})
    status, _raw, kb = _request(base + "/api/v1/knowledge/search?" + query, headers=auth, insecure=insecure)
    data = (kb or {}).get("data", {}) if isinstance(kb, dict) else {}
    items = data.get("items") or []
    parents = [item.get("parent_doc_id") for item in items]
    ids_ok = all(
        item.get("doc_id") == item.get("parent_doc_id") and item.get("chunk_id") is not None for item in items
    )
    diversity_ok = all(parents.count(parent) <= 2 for parent in set(parents))
    record(
        "knowledge/search",
        status == 200 and len(items) > 0 and bool(data.get("degraded")) is False and ids_ok and diversity_ok,
        f"http={status} total={len(items)} degraded={data.get('degraded')} ids_ok={ids_ok} diversity_ok={diversity_ok}",
        {"parents": parents, "mode": data.get("search_mode")},
    )

    status, _raw, trends = _request(
        base + "/api/v1/market/trends?craft_type=ceramic&time_range=6m", headers=auth, insecure=insecure
    )
    tdata = (trends or {}).get("data", {}) if isinstance(trends, dict) else {}
    record(
        "market/trends",
        status == 200 and int(tdata.get("sample_count") or 0) >= 5 and tdata.get("demand_level") is not None,
        f"http={status} sample_count={tdata.get('sample_count')} demand={tdata.get('demand_level')}",
    )

    status, _raw, mine = _request(base + "/api/v1/works/mine?page=1&page_size=10", headers=auth, insecure=insecure)
    works = ((mine or {}).get("data") or {}).get("items", []) if isinstance(mine, dict) else []
    record("works/mine", status == 200 and len(works) > 0, f"http={status} works={len(works)}")
    if works:
        work_id = works[0].get("id")
        status, _raw, matches = _request(
            base + f"/api/v1/market/matches/{work_id}?page=1&page_size=10", headers=auth, insecure=insecure
        )
        mdata = (matches or {}).get("data", {}) if isinstance(matches, dict) else {}
        total = int(mdata.get("total") or 0)
        record(
            f"market/matches/{work_id}",
            status == 200 and total > 0,
            f"http={status} total={total} (total=0 表示买家匹配未生成)",
        )

    status, _raw, sessions = _request(
        base + "/api/v1/agent/sessions?page=1&page_size=5", headers=auth, insecure=insecure
    )
    record(
        "agent/sessions",
        status == 200 and isinstance((sessions or {}).get("data", {}).get("items"), list),
        f"http={status}",
    )

    passed = all(item["ok"] for item in checks)
    return {"base_url": base, "passed": passed, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description="生产部署后只读验收")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--password-env", default="HERITAGELINK_EVAL_PASSWORD")
    parser.add_argument("--out", required=True)
    parser.add_argument("--insecure", action="store_true")
    args = parser.parse_args()
    password = os.environ.get(args.password_env)
    if not password:
        raise SystemExit(f"缺少环境变量 {args.password_env}")
    result = verify(args.base_url, username=args.username, password=password, insecure=args.insecure)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": result["passed"], "failed": [c["name"] for c in result["checks"] if not c["ok"]]}, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
