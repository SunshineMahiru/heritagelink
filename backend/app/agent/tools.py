"""智能体工具定义与注册（P3-06，智能体方案设计工具 1~10）。

每个工具包含名称、说明、JSON Schema 参数契约、超时与幂等标记；服务端在执行前校验
参数、继承调用用户认证上下文并再次校验对象权限。模型只能发起工具调用，不能传入
owner_id / confirmed_by 等授权字段（参数契约 additionalProperties=false）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.agent.usage import ToolUsage

MAX_RETRIES_PER_NODE = 2


class ToolError(Exception):
    """工具执行错误；retryable 决定状态机是否重试（权限/参数/预算错误不重试）。"""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class ToolContext:
    """工具执行上下文：由服务端从 JWT 注入，不接受模型填写。"""

    user_id: int
    role: str
    is_certified: bool = True
    session_id: int | None = None
    # 本次工具调用内的模型用量台账：由运行时注入，处理器在每次模型返回后记账。
    usage: ToolUsage | None = None


@dataclass
class ToolContract:
    name: str
    description: str
    parameters: dict[str, Any]
    timeout_seconds: float = 8.0
    idempotent: bool = True
    enabled: bool = True
    requires_inheritor: bool = False
    output_schema: dict[str, Any] | None = None


ToolHandler = Callable[[ToolContext, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass
class ToolResult:
    tool_name: str
    output: dict[str, Any]
    duration_ms: int = 0
    attempts: int = 1
    degraded: bool = False


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_value(field_name: str, value: Any, schema: Mapping[str, Any]) -> str | None:
    expected = schema.get("type")
    if expected == "integer":
        if not _is_int(value):
            return f"{field_name} 必须为整数"
    elif expected == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return f"{field_name} 必须为数字"
    elif expected == "string":
        if not isinstance(value, str):
            return f"{field_name} 必须为字符串"
    elif expected == "boolean":
        if not isinstance(value, bool):
            return f"{field_name} 必须为布尔值"
    elif expected == "array":
        if not isinstance(value, list):
            return f"{field_name} 必须为数组"
    elif expected == "object":
        if not isinstance(value, dict):
            return f"{field_name} 必须为对象"
        properties = schema.get("properties")
        if isinstance(properties, Mapping):
            if schema.get("additionalProperties") is False:
                unknown = sorted(set(value) - set(properties))
                if unknown:
                    return f"{field_name} 包含不允许的字段：{', '.join(unknown)}"
            for required in schema.get("required", []):
                if required not in value or value[required] is None:
                    return f"{field_name}.{required} 缺少必填字段"
            for key, item in value.items():
                if key in properties and item is not None:
                    nested_error = _validate_value(f"{field_name}.{key}", item, properties[key])
                    if nested_error:
                        return nested_error
    if "enum" in schema and value not in schema["enum"]:
        return f"{field_name} 取值不在允许范围"
    if "minimum" in schema and isinstance(value, (int, float)) and value < schema["minimum"]:
        return f"{field_name} 小于允许下限"
    if "maximum" in schema and isinstance(value, (int, float)) and value > schema["maximum"]:
        return f"{field_name} 超过允许上限"
    if expected == "string":
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return f"{field_name} 长度超过限制"
        if "minLength" in schema and len(value) < schema["minLength"]:
            return f"{field_name} 长度不足"
    if expected == "array":
        if "minItems" in schema and len(value) < schema["minItems"]:
            return f"{field_name} 数量不足"
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return f"{field_name} 数量超过限制"
        if schema.get("uniqueItems") and len(set(map(str, value))) != len(value):
            return f"{field_name} 不允许重复项"
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                error = _validate_value(f"{field_name}[{index}]", item, item_schema)
                if error:
                    return error
    return None


def validate_arguments(contract: ToolContract, arguments: Mapping[str, Any]) -> None:
    """按契约校验参数：拒绝未知字段、缺失必填字段与类型/范围错误。"""

    schema = contract.parameters
    properties: Mapping[str, Any] = schema.get("properties", {})
    if schema.get("additionalProperties") is False:
        unknown = sorted(set(arguments) - set(properties))
        if unknown:
            raise ToolError("INVALID_ARGUMENTS", f"不允许的参数：{', '.join(unknown)}")
    for required in schema.get("required", []):
        if required not in arguments or arguments[required] is None:
            raise ToolError("INVALID_ARGUMENTS", f"缺少必填参数：{required}")
    for key, value in arguments.items():
        if key in properties and value is not None:
            error = _validate_value(key, value, properties[key])
            if error:
                raise ToolError("INVALID_ARGUMENTS", error)


def validate_output(contract: ToolContract, output: Mapping[str, Any]) -> None:
    """按契约校验工具输出；未声明的字段不拦截，但类型/范围错误直接拒绝落库。"""

    schema = contract.output_schema
    if not schema:
        return
    error = _validate_value("output", dict(output), schema)
    if error:
        raise ToolError("TOOL_OUTPUT_INVALID", f"工具输出不符合契约：{error}", retryable=False)


def _object_schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required or [],
    }


def _output_schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    """工具输出只校验已声明字段的类型/范围，允许附加诊断字段（不拒绝额外键）。"""

    return {"type": "object", "properties": properties, "required": required or []}


def default_contracts() -> list[ToolContract]:
    """10 个 P0/P1 工具契约（参数与返回与智能体方案设计 5.2 节保持一致）。"""

    work_id = {"type": "integer", "minimum": 1}
    contracts = [
        ToolContract(
            name="analyze_work_image",
            description="对本人已上传作品的主图执行分类、风格与 Grad-CAM 分析，返回结构化分析结果。",
            parameters=_object_schema({"work_id": work_id}, ["work_id"]),
            timeout_seconds=20.0,
            requires_inheritor=True,
        ),
        ToolContract(
            name="search_knowledge",
            description="检索非遗知识库片段，返回带来源引用与相似度的结果。",
            parameters=_object_schema(
                {
                    "query": {"type": "string", "minLength": 1, "maxLength": 200},
                    "craft_type": {"type": "string", "enum": ["ceramic", "embroidery"]},
                    "sub_type": {"type": "string", "maxLength": 50},
                    "doc_type": {"type": "string", "enum": ["technique", "history", "market", "policy", "case"]},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                ["query"],
            ),
            timeout_seconds=5.0,
        ),
        ToolContract(
            name="generate_suggestions",
            description="基于后端装配的分析结果与知识片段生成 1~5 条改进建议。",
            parameters=_object_schema({"work_id": work_id, "focus": {"type": "string", "maxLength": 200}}, ["work_id"]),
            timeout_seconds=30.0,
            requires_inheritor=True,
        ),
        ToolContract(
            name="query_market_trend",
            description="查询静态市场种子数据的价格分布、热门风格与数据截止时间。",
            parameters=_object_schema(
                {
                    "craft_type": {"type": "string", "enum": ["ceramic", "embroidery"]},
                    "sub_type": {"type": "string", "maxLength": 50},
                    "time_range": {"type": "string", "enum": ["1m", "3m", "6m", "12m"]},
                },
                ["craft_type"],
            ),
            timeout_seconds=8.0,
        ),
        ToolContract(
            name="match_buyers",
            description="按作品工艺与价格区间匹配买家档案，返回匹配度与理由（不含联系方式）。",
            parameters=_object_schema(
                {
                    "work_id": work_id,
                    "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                ["work_id"],
            ),
            timeout_seconds=8.0,
        ),
        ToolContract(
            name="calculate_pricing",
            description="使用后端注入的复杂度与市场中位数执行 pricing-v1 确定性定价计算。",
            parameters=_object_schema(
                {
                    "work_id": work_id,
                    "material_cost": {"type": "number", "minimum": 0, "maximum": 1000000},
                    "hours_spent": {"type": "number", "minimum": 0, "maximum": 10000},
                    "hourly_rate": {"type": "number", "minimum": 0, "maximum": 10000},
                    "complexity_score": {"type": "number", "minimum": 0, "maximum": 100},
                },
                ["work_id", "material_cost", "hours_spent"],
            ),
            timeout_seconds=5.0,
        ),
        ToolContract(
            name="generate_copywriting",
            description="根据作品、分析、知识与已确认价格生成电商详情页/社交媒体短文/展览介绍文案。",
            parameters=_object_schema(
                {
                    "work_id": work_id,
                    "versions": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 3,
                        "uniqueItems": True,
                        "items": {"type": "string", "enum": ["ecommerce", "social", "exhibition"]},
                    },
                    "tone": {"type": "string", "enum": ["plain", "warm", "professional"]},
                    "user_requirements": {"type": "string", "maxLength": 500},
                    "base_revision": {"type": "integer", "minimum": 0},
                },
                ["work_id"],
            ),
            timeout_seconds=30.0,
            requires_inheritor=True,
        ),
        ToolContract(
            name="publish_work",
            description="在传承人确认后发布作品：站内发布或生成外部平台可复制文案，不调用外部平台。",
            parameters=_object_schema(
                {
                    "work_id": work_id,
                    "draft_id": work_id,
                    "platform": {"type": "string", "enum": ["heritage_link", "external_manual"]},
                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                    "content": {"type": "string", "minLength": 1, "maxLength": 20000},
                    "expected_draft_version": {"type": "integer", "minimum": 1},
                },
                ["work_id", "draft_id", "platform", "title", "content", "expected_draft_version"],
            ),
            timeout_seconds=10.0,
            requires_inheritor=True,
        ),
        ToolContract(
            name="get_work_detail",
            description="读取本人作品详情与最近一次分析结果（服务端再次校验所有权）。",
            parameters=_object_schema(
                {
                    "work_id": work_id,
                    "include_analysis": {"type": "boolean"},
                    "include_copies": {"type": "boolean"},
                },
                ["work_id"],
            ),
            timeout_seconds=5.0,
        ),
        ToolContract(
            name="list_inheritor_works",
            description="列出当前传承人的作品列表，支持状态与工艺筛选。",
            parameters=_object_schema(
                {
                    "craft_type": {"type": "string", "enum": ["ceramic", "embroidery"]},
                    "status": {
                        "type": "string",
                        "enum": ["draft", "analyzing", "analyzed", "matched", "published", "archived"],
                    },
                    "keyword": {"type": "string", "maxLength": 100},
                    "page": {"type": "integer", "minimum": 1, "maximum": 100000},
                    "page_size": {"type": "integer", "minimum": 1, "maximum": 20},
                }
            ),
            timeout_seconds=5.0,
            requires_inheritor=True,
        ),
    ]
    output_schemas: dict[str, dict[str, Any]] = {
        "analyze_work_image": _output_schema(
            {
                "analysis_id": {"type": "integer", "minimum": 1},
                "analysis_version": {"type": "string", "minLength": 1},
                "craft_type": {"type": "string", "enum": ["ceramic", "embroidery"]},
                "craft_confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "image_count": {"type": "integer", "minimum": 1},
                "uncertain_fields": {"type": "array", "items": {"type": "string"}},
                "degraded": {"type": "boolean"},
                "degradation_reasons": {"type": "array", "items": {"type": "string"}},
            },
            ["analysis_version", "craft_type", "craft_confidence", "image_count"],
        ),
        "search_knowledge": _output_schema(
            {
                "results": {"type": "array"},
                "items": {"type": "array"},
                "total": {"type": "integer", "minimum": 0},
                "degraded": {"type": "boolean"},
                "search_mode": {"type": "string"},
                "query_version": {"type": "string"},
            },
            ["results", "total", "degraded", "search_mode", "query_version"],
        ),
        "query_market_trend": _output_schema(
            {
                "trend_summary": {"type": "string"},
                "price_range": {"type": "object"},
                "sample_count": {"type": "integer", "minimum": 0},
                "degraded": {"type": "boolean"},
                "limitations": {"type": "array", "items": {"type": "string"}},
            },
            ["trend_summary", "price_range", "sample_count", "degraded"],
        ),
        "match_buyers": _output_schema(
            {
                "match_set_id": {"type": "integer", "minimum": 0},
                "work_id": {"type": "integer", "minimum": 1},
                "matches": {"type": "array"},
                "channels": {"type": "array"},
                "degraded": {"type": "boolean"},
                "limitations": {"type": "array", "items": {"type": "string"}},
            },
            ["match_set_id", "work_id", "matches", "channels", "degraded"],
        ),
        "calculate_pricing": _output_schema(
            {
                "pricing_id": {"type": "integer", "minimum": 1},
                "work_id": {"type": "integer", "minimum": 1},
                "input_snapshot": {"type": "object"},
                "suggested_price": {"type": "string"},
                "formula_version": {"type": "string"},
            },
            ["pricing_id", "work_id", "input_snapshot", "suggested_price", "formula_version"],
        ),
    }
    for contract in contracts:
        contract.output_schema = output_schemas.get(contract.name)
    return contracts


class ToolRegistry:
    """工具契约与执行器注册表（带超时控制与权限前置校验）。"""

    def __init__(self) -> None:
        self._contracts: dict[str, ToolContract] = {}
        self._handlers: dict[str, ToolHandler] = {}

    @classmethod
    def with_default_contracts(cls) -> ToolRegistry:
        registry = cls()
        for contract in default_contracts():
            registry.register_contract(contract)
        return registry

    def register_contract(self, contract: ToolContract) -> None:
        self._contracts[contract.name] = contract

    def register_handler(self, name: str, handler: ToolHandler) -> None:
        if name not in self._contracts:
            raise ValueError(f"工具契约未注册：{name}")
        self._handlers[name] = handler

    def contract(self, name: str) -> ToolContract:
        contract = self._contracts.get(name)
        if contract is None:
            raise ToolError("TOOL_NOT_FOUND", f"未知工具：{name}")
        return contract

    def contracts(self, *, enabled_only: bool = False) -> list[ToolContract]:
        items = list(self._contracts.values())
        if enabled_only:
            items = [item for item in items if item.enabled]
        return sorted(items, key=lambda item: item.name)

    def tool_specs(self) -> list[dict[str, Any]]:
        """OpenAI 兼容 function calling 工具清单（仅启用契约）。"""

        return [
            {
                "type": "function",
                "function": {
                    "name": contract.name,
                    "description": contract.description,
                    "parameters": contract.parameters,
                },
            }
            for contract in self.contracts(enabled_only=True)
        ]

    async def execute(self, name: str, arguments: Mapping[str, Any], context: ToolContext) -> ToolResult:
        contract = self.contract(name)
        if not contract.enabled:
            raise ToolError("TOOL_DISABLED", f"工具暂未启用：{name}")
        if contract.requires_inheritor and (context.role != "inheritor" or not context.is_certified):
            raise ToolError("FORBIDDEN", "当前用户无权执行该工具")
        validate_arguments(contract, arguments)
        handler = self._handlers.get(name)
        if handler is None:
            raise ToolError("TOOL_NOT_IMPLEMENTED", f"工具尚未接入执行器：{name}")
        loop = asyncio.get_running_loop()
        started = loop.time()
        try:
            output = await asyncio.wait_for(handler(context, dict(arguments)), timeout=contract.timeout_seconds)
        except TimeoutError as exc:
            raise ToolError("TOOL_TIMEOUT", f"工具执行超时：{name}", retryable=True) from exc
        duration_ms = int((loop.time() - started) * 1000)
        normalized_output = dict(output or {})
        validate_output(contract, normalized_output)
        return ToolResult(
            tool_name=name,
            output=normalized_output,
            duration_ms=duration_ms,
            degraded=bool(normalized_output.get("degraded", False)),
        )
