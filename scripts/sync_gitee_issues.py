#!/usr/bin/env python3
"""Gitee Issue 台账实时同步（90+ P1-4；仅只读，公开仓库无需 Token）。

输出 docs/testing/evidence/gitee-issues-2026-12-28.json：
- 实时拉取全部 state=all 的 Issue，统计 open/closed 数量、按标签/指派统计；
- 任何关闭项都保留编号、标题与链接，供报告/PPT 引用真实数字（不再手写“Issue 0”）。

用法（仓库根目录）：
  python scripts/sync_gitee_issues.py --repo theangelnextdoor/heritagelink --out docs/testing/evidence/gitee-issues-2026-12-28.json
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="theangelnextdoor/heritagelink")
    ap.add_argument("--out", default="docs/testing/evidence/gitee-issues-2026-12-28.json")
    ap.add_argument("--token-env", default="GITEE_TOKEN")
    args = ap.parse_args()
    import os

    token = os.environ.get(args.token_env)
    issues: list[dict] = []
    for page in range(1, 11):
        url = f"https://gitee.com/api/v5/repos/{args.repo}/issues?state=all&per_page=100&page={page}"
        if token:
            url += f"&access_token={token}"
        request = urllib.request.Request(url, headers={"User-Agent": "HeritageLink-Course-Audit"})
        with urllib.request.urlopen(request, timeout=30) as response:
            batch = json.loads(response.read().decode("utf-8"))
        if not batch:
            break
        issues.extend(batch)
        if len(batch) < 100:
            break
    rows = [
        {
            "number": item.get("number"),
            "title": item.get("title"),
            "state": item.get("state"),
            "created_at": item.get("created_at"),
            "finished_at": item.get("finished_at"),
            "labels": [label.get("name") if isinstance(label, dict) else label for label in (item.get("labels") or [])],
            "assignee": (item.get("assignee") or {}).get("login") if isinstance(item.get("assignee"), dict) else None,
            "html_url": item.get("html_url"),
        }
        for item in issues
    ]
    states = Counter(row["state"] for row in rows)
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "repo": args.repo,
        "source": "Gitee API v5 /repos/{repo}/issues?state=all（只读实时拉取）",
        "total": len(rows),
        "by_state": dict(sorted(states.items())),
        "open_issues": [row for row in rows if row["state"] == "open"],
        "closed_issues": [row for row in rows if row["state"] == "closed"],
        "note": "本文件为实时拉取结果，报告与 PPT 的开放/闭环数字以本 JSON 为准；2026-12-28 审计指出的 4 个生产缺陷仍需补登 Issue（见私有仓 Day14-B-QA-08 草稿）。",
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps({"total": report["total"], "by_state": report["by_state"], "repo": args.repo}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
