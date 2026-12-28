#!/usr/bin/env python3
"""Prompt 版本回归对比脚本（静态差异 + 可选真实大模型探针）。

用法：
  # 仅静态对比（不调用模型）
  python scripts/compare_prompts.py --agent-type chat --old-version v0.2 --new-version v0.3 --out prompt_regression.json

  # 静态 + 真实探针对比（使用后端 .env 中的 LLM 配置）
  python scripts/compare_prompts.py --agent-type chat --old-version v0.2 --new-version v0.3 \
    --probes scripts/prompt_regression_probes.json --live --out prompt_regression.json

说明：
- 只读对比两个已存在的提示词文件，不修改注册表、不自动切换线上版本；
- 对比维度：静态长度/结构/差异行数，以及探针通过率、平均 token、平均延迟；
- 回滚：提示词版本按注册表约束不得原地修改，回滚等价于回退对应提交或发布新版本；
  本脚本在结论中给出建议版本，实际切换须经评审并更新注册表哈希与版本号。
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import json
import re
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

PROMPTS_DIR = BACKEND_DIR / "app" / "agent" / "prompts"


def normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip() + "\n"


def static_metrics(text: str) -> dict[str, Any]:
    normalized = normalize(text)
    lines = normalized.splitlines()
    return {
        "chars": len(normalized),
        "lines": len(lines),
        "headings": sum(1 for line in lines if line.lstrip().startswith("#")),
        "list_items": sum(1 for line in lines if re.match(r"^\s*([-*]|\d+\.)\s", line)),
    }


def diff_summary(old_text: str, new_text: str) -> dict[str, Any]:
    old_lines = normalize(old_text).splitlines()
    new_lines = normalize(new_text).splitlines()
    diff = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=0))
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
    return {"added_lines": added, "removed_lines": removed, "changed": bool(diff)}


def load_prompt(agent_type: str, version: str) -> str:
    path = PROMPTS_DIR / agent_type / f"{version}.md"
    if not path.is_file():
        raise FileNotFoundError(f"提示词文件不存在：{path}")
    return path.read_text(encoding="utf-8")


def load_probes(path: str | Path, agent_type: str) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    probes = data.get(agent_type) or []
    return [item for item in probes if isinstance(item, dict) and item.get("user")]


def score_response(probe: dict[str, Any], content: str) -> dict[str, Any]:
    text = content or ""
    checks: dict[str, bool] = {}
    must_contain = probe.get("must_contain")
    if must_contain:
        checks["must_contain"] = all(str(token) in text for token in must_contain)
    must_contain_any = probe.get("must_contain_any")
    if must_contain_any:
        checks["must_contain_any"] = any(str(token) in text for token in must_contain_any)
    must_not_contain = probe.get("must_not_contain")
    if must_not_contain:
        checks["must_not_contain"] = not any(str(token) in text for token in must_not_contain)
    expected_json = probe.get("expected_json")
    if isinstance(expected_json, dict):
        required_keys = list(expected_json.get("required_keys") or [])
        try:
            cleaned = text.strip()
            if cleaned.startswith("```"):
                cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\n?|\n?```$", "", cleaned).strip()
            parsed = json.loads(cleaned)
            checks["json"] = isinstance(parsed, dict) and all(key in parsed for key in required_keys)
        except (ValueError, TypeError):
            checks["json"] = False
    passed = all(checks.values()) if checks else True
    return {"passed": passed, "checks": checks}


def _usage_tokens(usage: Any) -> int:
    if not isinstance(usage, dict):
        return 0
    for key in ("total_tokens", "prompt_tokens", "completion_tokens"):
        value = usage.get(key)
        if isinstance(value, (int, float)):
            return int(value)
    return 0


async def evaluate_live(
    prompts: dict[str, str],
    probes: list[dict[str, Any]],
    *,
    client: Callable[..., Awaitable[Any]],
    max_tokens: int,
) -> dict[str, Any]:
    results: dict[str, list[dict[str, Any]]] = {}
    for version, prompt_text in prompts.items():
        rows: list[dict[str, Any]] = []
        for probe in probes:
            started = time.perf_counter()
            result = await client(
                [
                    {"role": "system", "content": prompt_text},
                    {"role": "user", "content": probe["user"]},
                ],
                temperature=0,
                max_tokens=max_tokens,
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            content = str(getattr(result, "content", "") or "")
            scored = score_response(probe, content)
            rows.append(
                {
                    "probe_id": probe.get("id"),
                    "passed": scored["passed"],
                    "checks": scored["checks"],
                    "tokens": _usage_tokens(getattr(result, "usage", None)),
                    "latency_ms": latency_ms,
                    "model": getattr(result, "model", None),
                    "answer_preview": content[:200],
                }
            )
        total = len(rows)
        results[version] = rows
        passed = sum(1 for row in rows if row["passed"])
        results[f"{version}__summary"] = {
            "total": total,
            "passed": passed,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "avg_tokens": round(sum(row["tokens"] for row in rows) / total, 1) if total else 0.0,
            "avg_latency_ms": round(sum(row["latency_ms"] for row in rows) / total, 1) if total else 0.0,
        }
    return results


def summarize_live(live_results: dict[str, Any], versions: list[str]) -> dict[str, Any]:
    summary = {version: live_results.get(f"{version}__summary", {}) for version in versions}
    if len(versions) == 2:
        old, new = versions
        old_data = summary.get(old, {})
        new_data = summary.get(new, {})
        old_rate = float(old_data.get("pass_rate") or 0.0)
        new_rate = float(new_data.get("pass_rate") or 0.0)
        if new_rate > old_rate:
            winner = new
        elif old_rate > new_rate:
            winner = old
        else:
            old_tokens = float(old_data.get("avg_tokens") or 0.0)
            new_tokens = float(new_data.get("avg_tokens") or 0.0)
            winner = new if new_tokens <= old_tokens else old
        summary["winner"] = winner
    return summary


def render_markdown(
    agent_type: str,
    old_version: str,
    new_version: str,
    old_static: dict[str, Any],
    new_static: dict[str, Any],
    diff: dict[str, Any],
    live_summary: dict[str, Any] | None,
) -> str:
    lines = [
        f"# Prompt 回归对比 — {agent_type} {old_version} vs {new_version}",
        "",
        "## 静态对比",
        "",
        "| 指标 | 旧版 | 新版 |",
        "| --- | --- | --- |",
    ]
    for key in ("chars", "lines", "headings", "list_items"):
        lines.append(f"| {key} | {old_static.get(key)} | {new_static.get(key)} |")
    lines.extend(
        [
            "",
            f"- 差异：新增 {diff.get('added_lines')} 行、删除 {diff.get('removed_lines')} 行（有改动={diff.get('changed')}）",
            "",
        ]
    )
    if live_summary:
        lines.extend(
            [
                "## 真实探针对比",
                "",
                "| 版本 | 通过/总数 | 通过率 | 平均 tokens | 平均延迟 ms |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for version in (old_version, new_version):
            item = live_summary.get(version) or {}
            lines.append(
                f"| {version} | {item.get('passed')}/{item.get('total')} | {item.get('pass_rate')} | "
                f"{item.get('avg_tokens')} | {item.get('avg_latency_ms')} |"
            )
        lines.append("")
        lines.append(f"- 建议版本：**{live_summary.get('winner', '—')}**（仅基于本探针集，仍需评审确认）")
        lines.append(
            "- 回滚说明：提示词按注册表版本化管理，不得原地修改；回滚需回退对应提交或发布新版本并更新注册表哈希，"
            "经评审后再切换，不提供绕过评审的自动切换。"
        )
    return "\n".join(lines).rstrip() + "\n"


async def _run_live(
    args: argparse.Namespace,
    prompts: dict[str, str],
    probes: list[dict[str, Any]],
) -> dict[str, Any]:
    from app.core.config import Settings
    from app.llm.gateway import build_gateway_from_settings

    settings = Settings()
    if not settings.llm_base_url or not settings.llm_api_key:
        raise SystemExit("未配置 LLM_BASE_URL/LLM_API_KEY，无法执行真实探针对比")
    gateway = build_gateway_from_settings(settings)
    return await evaluate_live(prompts, probes, client=gateway.chat_text, max_tokens=args.max_tokens)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prompt 版本回归对比")
    parser.add_argument("--agent-type", default="chat")
    parser.add_argument("--old-version", default="v0.2")
    parser.add_argument("--new-version", default="v0.3")
    parser.add_argument("--probes", default=str(ROOT / "scripts" / "prompt_regression_probes.json"))
    parser.add_argument("--live", action="store_true", help="执行真实模型探针（消耗 token）")
    parser.add_argument("--max-tokens", type=int, default=300)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    old_text = load_prompt(args.agent_type, args.old_version)
    new_text = load_prompt(args.agent_type, args.new_version)
    old_static = static_metrics(old_text)
    new_static = static_metrics(new_text)
    diff = diff_summary(old_text, new_text)

    live_results: dict[str, Any] | None = None
    live_summary: dict[str, Any] | None = None
    if args.live:
        probes = load_probes(args.probes, args.agent_type)
        if not probes:
            raise SystemExit(f"探针集中没有 {args.agent_type} 的探针")
        live_results = asyncio.run(
            _run_live(args, {args.old_version: old_text, args.new_version: new_text}, probes)
        )
        live_summary = summarize_live(live_results, [args.old_version, args.new_version])

    result = {
        "agent_type": args.agent_type,
        "old_version": args.old_version,
        "new_version": args.new_version,
        "static": {args.old_version: old_static, args.new_version: new_static},
        "diff": diff,
        "live": live_summary,
        "live_details": live_results,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown = render_markdown(
        args.agent_type, args.old_version, args.new_version, old_static, new_static, diff, live_summary
    )
    out.with_suffix(".md").write_text(markdown, encoding="utf-8")
    print(
        json.dumps(
            {"agent_type": args.agent_type, "diff": diff, "live": live_summary and {k: v for k, v in live_summary.items() if k in (args.old_version, args.new_version, "winner")}},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
