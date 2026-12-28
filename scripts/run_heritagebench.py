#!/usr/bin/env python3
"""HeritageBench：一条命令汇总检索 / 智能体 / 模型 / 校准四类评测并判定达标项。

用法示例：
  python scripts/run_heritagebench.py --base-url https://8.166.120.59 \
    --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD \
    --queries data/knowledge/eval/eval_queries_2026-12-28.jsonl \
    --tasks scripts/eval_agent_tasks_2026-12-28.jsonl \
    --model-evaluation model/artifacts/real_2026-12-28-v3/evaluation/model_evaluation.json \
    --calibration model/artifacts/real_2026-12-28-v3/calibration_metrics.json \
    --out-dir docs/testing/evidence/heritagebench --insecure

说明：
- 检索/智能体为线上只读+会话评测（智能体会消耗 LLM token，加 ``--skip-agent`` 可跳过）；
- 模型与校准读取本地评测 JSON（由 model.evaluate.evaluate 与 model.evaluate.run_calibration 生成）；
- 达标阈值仅作判定，不修改也不伪造输入指标；未提供的分项在报告中标记为 skipped。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# 达标口径与《冲刺 90+ 改进清单》保持一致；未达标如实输出 false。
TARGETS = {
    "retrieval.hit_at_k": 0.90,
    "retrieval.mrr": 0.80,
    "agent.success_rate": 0.90,
    "agent.tool_accuracy": 0.90,
    "model.top1_accuracy": 0.85,
    "model.embroidery_subset_top1": 0.75,
    "model.xiang_xiu_recall": 0.70,
    "calibration.test_ece_after": 0.08,
}
LOWER_IS_BETTER = {"calibration.test_ece_after"}


def _load_module(name: str, filename: str) -> Any:
    path = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载评测模块：{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def summarize_retrieval(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "total": int(result.get("total") or 0),
        "k": int(result.get("k") or 0),
        "hit_at_k": float(result.get("hit_at_k") or 0.0),
        "mrr": float(result.get("mrr") or 0.0),
    }


def summarize_agent(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "total": int(result.get("total") or 0),
        "success_rate": float(result.get("success_rate") or 0.0),
        "tool_accuracy": float(result.get("tool_accuracy") or 0.0),
        "avg_tool_tokens": float(result.get("avg_tool_tokens") or 0.0),
        "elapsed_seconds": float(result.get("elapsed_seconds") or 0.0),
    }


def summarize_model(evaluation: dict[str, Any]) -> dict[str, Any]:
    metrics = evaluation.get("metrics") or {}
    labels = list(metrics.get("labels") or [])
    matrix = metrics.get("confusion_matrix") or []
    embroidery_labels = ("su_xiu", "xiang_xiu")
    subset_total = 0
    subset_correct = 0
    for row_index, label in enumerate(labels):
        if label in embroidery_labels and row_index < len(matrix):
            row = matrix[row_index]
            subset_total += int(sum(row))
            subset_correct += int(row[row_index])
    subset_top1 = round(subset_correct / subset_total, 4) if subset_total else None
    per_label = metrics.get("per_label") or {}
    xiang_xiu = per_label.get("xiang_xiu") or {}
    return {
        "model_version": evaluation.get("model_version"),
        "sample_count": int(evaluation.get("sample_count") or 0),
        "top1_accuracy": float(metrics.get("accuracy") or 0.0),
        "macro_f1": float(metrics.get("macro_f1") or 0.0),
        "top2_accuracy": float((metrics.get("top_k") or {}).get("k2") or 0.0),
        "craft_accuracy": float(evaluation.get("craft_accuracy") or 0.0),
        "embroidery_subset_top1": subset_top1,
        "embroidery_subset_total": subset_total,
        "xiang_xiu_recall": float(xiang_xiu["recall"]) if "recall" in xiang_xiu else None,
        "per_label": {
            label: {
                "precision": item.get("precision"),
                "recall": item.get("recall"),
                "f1": item.get("f1"),
                "support": item.get("support"),
            }
            for label, item in per_label.items()
        },
    }


def summarize_calibration(calibration: dict[str, Any]) -> dict[str, Any]:
    return {
        "temperature": calibration.get("temperature"),
        "validation_ece_before": calibration.get("validation_ece_before"),
        "validation_ece_after": calibration.get("validation_ece_after"),
        "test_ece_before": calibration.get("test_ece_before"),
        "test_ece_after": calibration.get("test_ece_after"),
        "test_accuracy": calibration.get("test_accuracy"),
    }


def evaluate_targets(summary: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    components = summary.get("components") or {}
    for key, target in TARGETS.items():
        group, metric = key.split(".", 1)
        value = (components.get(group) or {}).get(metric)
        if value is None:
            checks.append({"metric": key, "target": target, "actual": None, "passed": None})
            continue
        actual = float(value)
        passed = actual <= target if key in LOWER_IS_BETTER else actual >= target
        checks.append({"metric": key, "target": target, "actual": round(actual, 4), "passed": passed})
    return checks


def render_markdown(summary: dict[str, Any], checks: list[dict[str, Any]]) -> str:
    lines = [
        "# HeritageBench 评测汇总",
        "",
        f"- 生成时间：{summary.get('generated_at')}",
        "- 说明：本文件由 `scripts/run_heritagebench.py` 根据原始评测 JSON 自动汇总，指标值未做修饰。",
        "",
        "## 达标判定",
        "",
        "| 指标 | 目标 | 实测 | 结果 |",
        "| --- | --- | --- | --- |",
    ]
    for item in checks:
        actual = "—" if item["actual"] is None else f"{item['actual']:.4f}".rstrip("0").rstrip(".")
        if item["passed"] is None:
            result = "SKIPPED"
        else:
            result = "PASS" if item["passed"] else "FAIL"
        lines.append(f"| {item['metric']} | {item['target']} | {actual} | {result} |")
    lines.extend(["", "## 分项摘要", ""])
    components = summary.get("components") or {}
    for name, label in (
        ("retrieval", "知识检索（Hit@K / MRR）"),
        ("agent", "智能体任务（成功率 / 工具正确率）"),
        ("model", "子类模型（Top-1 / macro-F1 / 刺绣子群 / 湘绣召回）"),
        ("calibration", "置信度校准（温度缩放 / ECE）"),
    ):
        payload = components.get(name)
        lines.append(f"### {label}")
        if not payload:
            lines.append("")
            lines.append("未提供该分项数据（skipped）。")
            lines.append("")
            continue
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(payload, ensure_ascii=False, indent=2))
        lines.append("```")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_benchmark(
    *,
    retrieval: dict[str, Any] | None = None,
    agent: dict[str, Any] | None = None,
    model_evaluation: dict[str, Any] | None = None,
    calibration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    components: dict[str, Any] = {}
    if retrieval is not None:
        components["retrieval"] = summarize_retrieval(retrieval)
    if agent is not None:
        components["agent"] = summarize_agent(agent)
    if model_evaluation is not None:
        components["model"] = summarize_model(model_evaluation)
    if calibration is not None:
        components["calibration"] = summarize_calibration(calibration)
    summary: dict[str, Any] = {
        "benchmark": "HeritageBench",
        "benchmark_version": "v1",
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "components": components,
    }
    checks = evaluate_targets(summary)
    summary["checks"] = checks
    passed = sum(1 for item in checks if item["passed"] is True)
    evaluated = sum(1 for item in checks if item["passed"] is not None)
    summary["passed_checks"] = passed
    summary["evaluated_checks"] = evaluated
    summary["total_checks"] = len(checks)
    return summary


def _read_json(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    file = Path(path)
    if not file.is_file():
        raise SystemExit(f"文件不存在：{file}")
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"JSON 顶层必须为对象：{file}")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HeritageBench 评测汇总")
    parser.add_argument("--base-url")
    parser.add_argument("--username")
    parser.add_argument("--password-env", default="HERITAGELINK_EVAL_PASSWORD")
    parser.add_argument("--queries")
    parser.add_argument("--tasks")
    parser.add_argument("--model-evaluation")
    parser.add_argument("--calibration")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--timeout-seconds", type=float, default=180.0)
    parser.add_argument("--insecure", action="store_true")
    parser.add_argument("--skip-retrieval", action="store_true")
    parser.add_argument("--skip-agent", action="store_true")
    parser.add_argument("--reuse-retrieval")
    parser.add_argument("--reuse-agent")
    args = parser.parse_args(argv)

    retrieval_result: dict[str, Any] | None = _read_json(args.reuse_retrieval)
    agent_result: dict[str, Any] | None = _read_json(args.reuse_agent)
    if args.queries and not args.skip_retrieval and retrieval_result is None:
        password = os.environ.get(args.password_env)
        if not password or not args.base_url or not args.username:
            raise SystemExit("线上检索评测需要 --base-url/--username 与密码环境变量")
        eval_retrieval = _load_module("eval_retrieval", "eval_retrieval.py")
        retrieval_result = eval_retrieval.evaluate_online(
            eval_retrieval.load_queries(args.queries),
            base_url=args.base_url,
            username=args.username,
            password=password,
            top_k=args.top_k,
            insecure=args.insecure,
        )
    if args.tasks and not args.skip_agent and agent_result is None:
        password = os.environ.get(args.password_env)
        if not password or not args.base_url or not args.username:
            raise SystemExit("线上智能体评测需要 --base-url/--username 与密码环境变量")
        eval_agent = _load_module("eval_agent", "eval_agent.py")
        agent_result = eval_agent.evaluate_online(
            eval_agent.load_tasks(args.tasks),
            base_url=args.base_url,
            username=args.username,
            password=password,
            insecure=args.insecure,
            timeout_seconds=args.timeout_seconds,
        )

    summary = run_benchmark(
        retrieval=retrieval_result,
        agent=agent_result,
        model_evaluation=_read_json(args.model_evaluation),
        calibration=_read_json(args.calibration),
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "heritagebench_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "heritagebench_report.md").write_text(
        render_markdown(summary, summary["checks"]), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "passed": summary["passed_checks"],
                "evaluated": summary["evaluated_checks"],
                "total": summary["total_checks"],
                "out_dir": str(out_dir),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
