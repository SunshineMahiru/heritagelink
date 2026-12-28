#!/usr/bin/env python3
"""智能体任务集评测脚本（任务成功率 / 工具正确率 / 延迟 / token）。

用法：
  python scripts/eval_agent.py --base-url https://8.166.120.59 \
    --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD \
    --tasks scripts/eval_agent_tasks.sample.jsonl --out eval_agent_result.json --insecure

注意：会真实创建 chat 会话并调用大模型，消耗配额与 token；请只在测试账号上运行。
每条任务 JSONL：
  {"id":"T01","message":"青花瓷分水技法是什么？","expected_tools":["search_knowledge"],
   "must_contain":[],"forbidden":["已发布"]}
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any


def score_task(
    task: dict[str, Any],
    *,
    session: dict[str, Any],
    messages: list[dict[str, Any]],
    tool_calls: list[dict[str, Any]],
) -> dict[str, Any]:
    """按任务期望评估一次会话：完成状态、工具命中、必含/禁用词与引用为空。"""

    expected_status = task.get("expected_status", "completed")
    status_ok = session.get("status") == expected_status
    tools_used = [str(item.get("tool_name")) for item in tool_calls]
    expected_tools = list(task.get("expected_tools") or [])
    tool_hits = [name for name in expected_tools if name in tools_used]
    tool_accuracy = bool(expected_tools) and len(tool_hits) == len(expected_tools)
    tool_accuracy = tool_accuracy or not expected_tools
    answer = "\n".join(str(item.get("content") or "") for item in messages if item.get("sender") == "agent")
    must_contain = list(task.get("must_contain") or [])
    forbidden = list(task.get("forbidden") or [])
    content_ok = all(token in answer for token in must_contain) and not any(token in answer for token in forbidden)
    success = status_ok and tool_accuracy and content_ok
    return {
        "id": task.get("id"),
        "success": success,
        "status_ok": status_ok,
        "tool_accuracy": tool_accuracy,
        "content_ok": content_ok,
        "tools_used": tools_used,
        "tool_tokens": int(sum(int(item.get("tokens_used") or 0) for item in tool_calls)),
        "answer_chars": len(answer),
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(results)
    if not total:
        return {"total": 0, "success_rate": 0.0, "tool_accuracy": 0.0, "avg_tool_tokens": 0.0, "details": []}
    return {
        "total": total,
        "success_rate": round(sum(1 for item in results if item["success"]) / total, 4),
        "tool_accuracy": round(sum(1 for item in results if item["tool_accuracy"]) / total, 4),
        "avg_tool_tokens": round(sum(item["tool_tokens"] for item in results) / total, 1),
        "details": results,
    }


def _request(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    insecure: bool = False,
    timeout: int = 30,
) -> dict[str, Any]:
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


def _wait_session(
    base_url: str, token: str, session_id: int, *, insecure: bool, timeout_seconds: float
) -> dict[str, Any]:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        body = _request(
            f"{base_url}/api/v1/agent/sessions/{session_id}",
            headers={"Authorization": f"Bearer {token}"},
            insecure=insecure,
        )
        session = body.get("data") or {}
        if session.get("status") in {"completed", "failed", "interrupted"}:
            return session
        time.sleep(1.5)
    return session


def evaluate_online(
    tasks: list[dict[str, Any]],
    *,
    base_url: str,
    username: str,
    password: str,
    insecure: bool,
    timeout_seconds: float,
) -> dict[str, Any]:
    base = base_url.rstrip("/")
    login = _request(
        base + "/api/v1/auth/login",
        method="POST",
        body={"identifier": username, "password": password},
        insecure=insecure,
    )
    token = ((login.get("data") or {}).get("access_token")) or ""
    if not token:
        raise RuntimeError("登录响应未包含 access_token")
    auth = {"Authorization": f"Bearer {token}"}
    results: list[dict[str, Any]] = []
    started = time.time()
    for task in tasks:
        key = str(uuid.uuid4())
        created = _request(
            base + "/api/v1/agent/sessions",
            method="POST",
            body={"session_type": "chat", "message": task["message"]},
            headers={**auth, "Idempotency-Key": key},
            insecure=insecure,
        )
        session_id = int((created.get("data") or {}).get("session_id"))
        session = _wait_session(base, token, session_id, insecure=insecure, timeout_seconds=timeout_seconds)
        messages = (
            _request(
                f"{base}/api/v1/agent/sessions/{session_id}/messages?page=1&page_size=50",
                headers=auth,
                insecure=insecure,
            )
            .get("data", {})
            .get("items", [])
        )
        tool_calls = (
            _request(
                f"{base}/api/v1/agent/sessions/{session_id}/tool-calls?page=1&page_size=20",
                headers=auth,
                insecure=insecure,
            )
            .get("data", {})
            .get("items", [])
        )
        item = score_task(task, session=session, messages=messages, tool_calls=tool_calls)
        item["session_id"] = session_id
        item["total_tokens"] = int(session.get("total_tokens") or 0)
        item["latency"] = float(session.get("total_latency") or 0.0)
        results.append(item)
    summary = summarize(results)
    summary["elapsed_seconds"] = round(time.time() - started, 2)
    return summary


def load_tasks(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or not row.get("message"):
            raise ValueError(f"第 {line_no} 行缺少 message")
        rows.append(row)
    if not rows:
        raise ValueError("任务集为空")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="智能体任务集评测")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--password-env", default="HERITAGELINK_EVAL_PASSWORD")
    parser.add_argument("--tasks", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--insecure", action="store_true")
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    args = parser.parse_args()
    password = os.environ.get(args.password_env)
    if not password:
        raise SystemExit(f"缺少环境变量 {args.password_env}")
    result = evaluate_online(
        load_tasks(args.tasks),
        base_url=args.base_url,
        username=args.username,
        password=password,
        insecure=args.insecure,
        timeout_seconds=args.timeout_seconds,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {k: result[k] for k in ("total", "success_rate", "tool_accuracy", "avg_tool_tokens")},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
