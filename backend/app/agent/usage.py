"""单次工具执行期间的模型调用用量台账。

大模型调用在网关返回后立即记账：即使后续输出校验失败被重试、预算熔断或以错误结束，
已经真实消耗的 tokens 与估算成本也会保留，由运行时写入 ``agent_tool_calls``，
避免只统计最后一次成功调用导致成本恒为 0 或漏记失败尝试。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

_COST_QUANT = Decimal("0.000001")


def _non_negative_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(int(value), 0)


def _parse_usage(usage: dict[str, Any]) -> tuple[int, int, int, int]:
    """返回 (输入、输出、缓存命中输入、总 token)。"""

    prompt = _non_negative_int(usage.get("prompt_tokens"))
    completion = _non_negative_int(usage.get("completion_tokens"))
    total = _non_negative_int(usage.get("total_tokens"))
    if total <= 0:
        total = prompt + completion
    cached = _non_negative_int(usage.get("cached_tokens"))
    if cached <= 0:
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached = _non_negative_int(details.get("cached_tokens"))
    if cached <= 0:
        cached = _non_negative_int(usage.get("prompt_cache_hit_tokens"))
    return prompt, completion, min(cached, prompt) if prompt else cached, total


@dataclass
class ToolUsage:
    """一次工具调用内的模型用量累计（可变对象，挂在 ToolContext 上）。"""

    calls: list[dict[str, Any]] = field(default_factory=list)
    tokens: int = 0
    cost: Decimal = Decimal("0")

    def record(self, result: Any, *, kind: str = "text") -> None:
        """记录一次已成功返回的模型调用（多供应商网关已回传实际模型与估算成本）。"""

        raw_usage = getattr(result, "usage", None)
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        prompt, completion, cached, total = _parse_usage(usage)
        raw_cost = getattr(result, "estimated_cost", 0.0)
        try:
            cost = Decimal(str(raw_cost if raw_cost is not None else 0.0))
        except Exception:  # noqa: BLE001 - 异常成本按 0 记账，不影响模型结果返回
            cost = Decimal("0")
        if not cost.is_finite() or cost < 0:
            cost = Decimal("0")
        cost = cost.quantize(_COST_QUANT)
        self.calls.append(
            {
                "modality": kind,
                "provider": getattr(result, "provider", None),
                "model": getattr(result, "model", None),
                "prompt_tokens": prompt,
                "cached_input_tokens": cached,
                "completion_tokens": completion,
                "total_tokens": total,
                "estimated_cost": float(cost),
                "price_version": getattr(result, "price_version", None),
            }
        )
        self.tokens += total
        self.cost += cost

    @property
    def has_calls(self) -> bool:
        return bool(self.calls)

    @property
    def cost_value(self) -> float:
        return float(self.cost.quantize(_COST_QUANT))

    def detail(self) -> dict[str, Any] | None:
        """输入/输出/缓存 token 与逐次调用明细，写入工具调用记录供对账。"""

        if not self.calls:
            return None
        return {
            "prompt_tokens": sum(int(item["prompt_tokens"]) for item in self.calls),
            "cached_input_tokens": sum(int(item["cached_input_tokens"]) for item in self.calls),
            "completion_tokens": sum(int(item["completion_tokens"]) for item in self.calls),
            "total_tokens": self.tokens,
            "estimated_cost": self.cost_value,
            "calls": [dict(item) for item in self.calls],
        }
