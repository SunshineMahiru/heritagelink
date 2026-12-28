#!/usr/bin/env python3
"""把评测/验收 JSON 汇总为答辩用 Markdown 证据摘要（避免手工抄数字）。

用法：
  python scripts/build_evidence_report.py --out evidence_report.md \
    --retrieval eval_retrieval_result.json --agent eval_agent_result.json \
    --model model_evaluation.json --production production_verify_result.json
未提供的文件自动跳过；输出仅引用输入 JSON 中的原始值。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _load(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    file = Path(path)
    if not file.is_file():
        return None
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value) if value is not None else "—"


def build_report(
    *,
    retrieval: dict[str, Any] | None = None,
    agent: dict[str, Any] | None = None,
    model: dict[str, Any] | None = None,
    production: dict[str, Any] | None = None,
) -> str:
    lines = ["# HeritageLink 评测与验收证据摘要", ""]
    lines.append("> 本文件由 `scripts/build_evidence_report.py` 从原始 JSON 自动汇总，请勿手工修改数字。")
    lines.append("")

    if retrieval:
        lines.extend(
            [
                "## 1. 知识检索评测",
                "",
                f"- 样本数：{_fmt(retrieval.get('total'))}；Top-K：{_fmt(retrieval.get('k'))}",
                f"- Hit@K：**{_fmt(retrieval.get('hit_at_k'))}**；MRR：**{_fmt(retrieval.get('mrr'))}**",
                "",
            ]
        )
    if agent:
        lines.extend(
            [
                "## 2. 智能体任务评测",
                "",
                f"- 任务数：{_fmt(agent.get('total'))}",
                f"- 任务成功率：**{_fmt(agent.get('success_rate'))}**；工具正确率：**{_fmt(agent.get('tool_accuracy'))}**",
                f"- 平均工具 token：{_fmt(agent.get('avg_tool_tokens'))}；总耗时：{_fmt(agent.get('elapsed_seconds'))}s",
                "",
            ]
        )
    if model:
        metrics = model.get("metrics") or {}
        top_k = metrics.get("top_k") or {}
        lines.extend(
            [
                "## 3. 模型评测",
                "",
                f"- 模型版本：{_fmt(model.get('model_version'))}；样本数：{_fmt(model.get('sample_count'))}",
                f"- 子类 Top-1：**{_fmt(metrics.get('accuracy'))}**；macro-F1：**{_fmt(metrics.get('macro_f1'))}**",
                f"- Top-2：{_fmt(top_k.get('k2'))}；工艺大类准确率：{_fmt(model.get('craft_accuracy'))}",
                "",
            ]
        )
        per_label = metrics.get("per_label") or {}
        if per_label:
            lines.extend(["| 子类 | precision | recall | f1 | support |", "| --- | --- | --- | --- | --- |"])
            for label, item in per_label.items():
                lines.append(
                    f"| {label} | {_fmt(item.get('precision'))} | {_fmt(item.get('recall'))} | "
                    f"{_fmt(item.get('f1'))} | {_fmt(item.get('support'))} |"
                )
            lines.append("")
    if production:
        checks = production.get("checks") or []
        passed = sum(1 for item in checks if item.get("ok"))
        lines.extend(
            [
                "## 4. 生产验收",
                "",
                f"- 总体：**{'通过' if production.get('passed') else '未通过'}**（{passed}/{len(checks)} 项）",
                f"- 地址：{_fmt(production.get('base_url'))}",
                "",
                "| 检查项 | 结果 | 说明 |",
                "| --- | --- | --- |",
            ]
        )
        for item in checks:
            lines.append(
                f"| {item.get('name')} | {'PASS' if item.get('ok') else 'FAIL'} | {str(item.get('detail', ''))[:160]} |"
            )
        lines.append("")
    if len(lines) <= 3:
        lines.append("暂无可用输入 JSON。")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="生成评测证据摘要")
    parser.add_argument("--out", required=True)
    parser.add_argument("--retrieval")
    parser.add_argument("--agent")
    parser.add_argument("--model")
    parser.add_argument("--production")
    args = parser.parse_args()
    report = build_report(
        retrieval=_load(args.retrieval),
        agent=_load(args.agent),
        model=_load(args.model),
        production=_load(args.production),
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
