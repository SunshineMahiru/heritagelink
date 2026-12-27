"""多供应商路由与预算接入（P3-32，模型计费方案 1A 的可选 provider 改造）。

- ``LLM_PROVIDERS_JSON`` 按顺序配置多个 OpenAI 兼容供应商（如智谱付费主用、
  智谱免费兜底、DeepSeek 备选）；未配置时回退到既有单供应商环境变量；
- 单供应商内部沿用 ``LLMGateway`` 的主备模型与重试机制；供应商之间在遇到
  限流、额度、鉴权、超时或 5xx 时按顺序切换，参数错误（HTTP 400）不切换；
- 传入 ``budget_context`` 时，调用前按主供应商单价保守预占三级额度，
  成功后按实际 usage 结算，发送失败全额释放；预算硬熔断不重试、不切换。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from app.llm.budget import BudgetGuard, BudgetPort, ModelPrice, RedisBudgetGuard
from app.llm.gateway import LLMGateway, LLMGatewayError, LLMResult

# 触发切换到下一供应商的可重试/不可用状态；HTTP 400 属于请求本身错误，不切换。
_PROVIDER_SWITCH_STATUS = frozenset({401, 402, 403, 404, 408, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class BudgetContext:
    """一次大模型调用所属的会话与用户（用于三级预算计数）。"""

    session_id: str | None
    user_id: int | str | None


@dataclass(frozen=True)
class ProviderConfig:
    """单个 OpenAI 兼容供应商配置。"""

    name: str
    base_url: str
    api_key: str
    text_models: tuple[str, ...] = ()
    vl_models: tuple[str, ...] = ()
    thinking_disabled: bool = True
    paid: bool = False
    input_per_million: Decimal = Decimal("0")
    cached_input_per_million: Decimal = Decimal("0")
    output_per_million: Decimal = Decimal("0")
    price_version: str = "free-v1"


def _to_decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def _provider_from_mapping(item: Mapping[str, Any]) -> ProviderConfig:
    text_models = item.get("text_models") or []
    vl_models = item.get("vl_models") or []
    if not isinstance(text_models, (list, tuple)) or not isinstance(vl_models, (list, tuple)):
        raise LLMGatewayError("供应商配置的 text_models / vl_models 必须为数组")
    return ProviderConfig(
        name=str(item.get("name") or "default"),
        base_url=str(item.get("base_url") or ""),
        api_key=str(item.get("api_key") or ""),
        text_models=tuple(str(model) for model in text_models if str(model)),
        vl_models=tuple(str(model) for model in vl_models if str(model)),
        thinking_disabled=bool(item.get("thinking_disabled", True)),
        paid=bool(item.get("paid", False)),
        input_per_million=_to_decimal(item.get("input_per_million", "0")),
        cached_input_per_million=_to_decimal(item.get("cached_input_per_million", "0")),
        output_per_million=_to_decimal(item.get("output_per_million", "0")),
        price_version=str(item.get("price_version") or ("price-v1" if item.get("paid") else "free-v1")),
    )


def parse_provider_configs(
    raw: str | Sequence[Mapping[str, Any]] | None, settings: Any | None = None
) -> list[ProviderConfig]:
    """解析 ``LLM_PROVIDERS_JSON``；为空时按旧单供应商配置回退。"""

    items: Sequence[Mapping[str, Any]]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            items = []
        else:
            try:
                loaded = json.loads(text)
            except json.JSONDecodeError as exc:
                raise LLMGatewayError("LLM_PROVIDERS_JSON 不是合法 JSON") from exc
            if not isinstance(loaded, list):
                raise LLMGatewayError("LLM_PROVIDERS_JSON 必须为数组")
            items = loaded
    elif raw:
        items = raw
    else:
        items = []
    if items:
        providers = [_provider_from_mapping(item) for item in items]
        if not any(provider.text_models for provider in providers):
            raise LLMGatewayError("多供应商配置中至少需要一个文本模型")
        return providers
    if settings is None:
        return []
    return [
        ProviderConfig(
            name="default",
            base_url=str(settings.llm_base_url or ""),
            api_key=str(settings.llm_api_key or ""),
            text_models=(
                str(settings.llm_text_model or ""),
                str(settings.llm_text_fallback or ""),
            ),
            vl_models=(
                str(settings.llm_vl_model or ""),
                str(settings.llm_vl_fallback or ""),
            ),
            thinking_disabled=bool(settings.llm_thinking_disabled),
            paid=False,
        )
    ]


def estimate_messages_tokens(messages: Sequence[Mapping[str, Any]]) -> int:
    """保守估算输入 token：按字符数计（中文约 1 字 1 token，不低估）。"""

    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, Mapping) and part.get("type") == "text":
                    total += len(str(part.get("text") or ""))
    return max(total, 1)


class MultiProviderGateway:
    """按顺序路由多个供应商，并可选接入三级预算守卫。"""

    def __init__(
        self,
        providers: Sequence[ProviderConfig],
        *,
        budget: BudgetPort | None = None,
        timeout_seconds: float = 30.0,
        max_attempts: int = 3,
        default_max_output_tokens: int = 1024,
        transport: Any | None = None,
        sleep: Any | None = None,
    ) -> None:
        if not providers:
            raise LLMGatewayError("至少需要配置一个 LLM 供应商")
        self._entries: list[tuple[ProviderConfig, LLMGateway]] = []
        for provider in providers:
            gateway = LLMGateway(
                base_url=provider.base_url,
                api_key=provider.api_key,
                text_models=provider.text_models,
                vl_models=provider.vl_models,
                timeout_seconds=timeout_seconds,
                max_attempts=max_attempts,
                thinking_disabled=provider.thinking_disabled,
                transport=transport,
                sleep=sleep,
            )
            self._entries.append((provider, gateway))
        self._budget = budget
        self._default_max_output_tokens = default_max_output_tokens

    @property
    def provider_names(self) -> tuple[str, ...]:
        return tuple(provider.name for provider, _ in self._entries)

    def _price_for(self, provider: ProviderConfig, model: str) -> ModelPrice:
        return ModelPrice(
            model=model,
            input_per_million=provider.input_per_million,
            cached_input_per_million=provider.cached_input_per_million,
            output_per_million=provider.output_per_million,
            version=provider.price_version,
        )

    async def chat_text(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        response_format: Mapping[str, Any] | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
        tool_choice: str | None = None,
        budget_context: BudgetContext | None = None,
        input_tokens: int | None = None,
    ) -> LLMResult:
        async def call(gateway: LLMGateway) -> LLMResult:
            return await gateway.chat_text(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                tools=tools,
                tool_choice=tool_choice,
            )

        estimated_input = input_tokens if input_tokens is not None else estimate_messages_tokens(messages)
        return await self._call(
            call,
            budget_context=budget_context,
            input_tokens=estimated_input,
            max_tokens=max_tokens,
            image_count=0,
        )

    async def chat_vision(
        self,
        prompt: str,
        image_url: str,
        *,
        temperature: float = 0.1,
        max_tokens: int = 800,
        budget_context: BudgetContext | None = None,
        input_tokens: int | None = None,
    ) -> LLMResult:
        async def call(gateway: LLMGateway) -> LLMResult:
            return await gateway.chat_vision(prompt, image_url, temperature=temperature, max_tokens=max_tokens)

        estimated_input = input_tokens if input_tokens is not None else max(len(prompt), 1)
        return await self._call(
            call,
            budget_context=budget_context,
            input_tokens=estimated_input,
            max_tokens=max_tokens,
            image_count=1,
        )

    async def _call(
        self,
        call: Any,
        *,
        budget_context: BudgetContext | None,
        input_tokens: int,
        max_tokens: int,
        image_count: int,
    ) -> LLMResult:
        request_id: str | None = None
        if self._budget is not None and budget_context is not None:
            primary, _ = self._entries[0]
            primary_model = primary.text_models[0] if primary.text_models else "unknown"
            price = self._price_for(primary, primary_model)
            request_id = uuid.uuid4().hex
            await self._budget.reserve(
                request_id,
                session_id=budget_context.session_id,
                user_id=budget_context.user_id,
                input_tokens=input_tokens,
                max_output_tokens=max_tokens or self._default_max_output_tokens,
                image_count=image_count,
                price=price,
            )
        try:
            last_error: LLMGatewayError | None = None
            for provider, gateway in self._entries:
                try:
                    result = await call(gateway)
                except LLMGatewayError as exc:
                    last_error = exc
                    status = exc.last_status
                    if status is not None and status not in _PROVIDER_SWITCH_STATUS:
                        if request_id is not None:
                            await self._budget.release(request_id)  # type: ignore[union-attr]
                        raise
                    continue
                usage = result.usage or {}
                price = self._price_for(provider, result.model)
                estimated_cost = price.cost(
                    input_tokens=int(usage.get("prompt_tokens") or input_tokens),
                    output_tokens=int(usage.get("completion_tokens") or max(len(result.content), 1)),
                    cached_input_tokens=int(usage.get("cached_tokens") or 0),
                    image_tokens=0,
                )
                result = replace(
                    result,
                    provider=provider.name,
                    estimated_cost=float(estimated_cost),
                    price_version=price.version,
                )
                if request_id is not None and self._budget is not None:
                    await self._budget.settle(
                        request_id,
                        input_tokens=int(usage.get("prompt_tokens") or input_tokens),
                        output_tokens=int(usage.get("completion_tokens") or max(len(result.content), 1)),
                        cached_input_tokens=int(usage.get("cached_tokens") or 0),
                        image_tokens=0,
                        cost=estimated_cost,
                    )
                return result
            if request_id is not None:
                await self._budget.release(request_id)  # type: ignore[union-attr]
            assert last_error is not None
            raise last_error
        except BaseException:
            # 外层工具超时（asyncio.wait_for）会取消 LLM 协程并抛出 CancelledError（BaseException）；
            # release 在内存与 Redis 实现中均幂等，shield 防止清理过程被再次取消，且不得掩盖原始异常。
            if request_id is not None and self._budget is not None:
                with suppress(Exception):
                    await asyncio.shield(self._budget.release(request_id))
            raise


def _build_price(primary: ProviderConfig, model: str) -> ModelPrice:
    return ModelPrice(
        model=model,
        input_per_million=primary.input_per_million,
        cached_input_per_million=primary.cached_input_per_million,
        output_per_million=primary.output_per_million,
        version=primary.price_version,
    )


def _build_limits(settings: Any) -> Any:
    from app.llm.budget import BudgetLimits

    return BudgetLimits(
        session_token_limit=int(getattr(settings, "llm_session_token_limit", 20000)),
        session_cost_limit=Decimal(str(getattr(settings, "llm_session_cost_limit", "0.05"))),
        user_daily_token_limit=int(getattr(settings, "llm_user_daily_token_limit", 100000)),
        user_daily_cost_limit=Decimal(str(getattr(settings, "llm_user_daily_cost_limit", "1.00"))),
        global_daily_cost_limit=Decimal(str(getattr(settings, "llm_global_daily_cost_limit", "100.00"))),
    )


def build_gateway_from_settings_v2(settings: Any) -> MultiProviderGateway:
    """按配置构建支持多供应商与预算熔断的网关。

    生产启用 ``REDIS_URL`` 时使用 ``RedisBudgetGuard`` 在 Worker 与 backend 之间共享三级额度；
    未配置 Redis（本地开发/单测）时退回进程内 ``BudgetGuard``。
    """

    providers = parse_provider_configs(getattr(settings, "llm_providers_json", None), settings)
    budget: BudgetPort | None = None
    if providers:
        primary = providers[0]
        model = primary.text_models[0] if primary.text_models else "unknown"
        if getattr(settings, "llm_budget_enabled", False):
            limits = _build_limits(settings)
            price = _build_price(primary, model)
            timezone_name = str(getattr(settings, "app_timezone", "Asia/Shanghai") or "Asia/Shanghai")
            redis_url = getattr(settings, "redis_url", None)
            if redis_url:
                budget = RedisBudgetGuard(
                    limits=limits,
                    price=price,
                    redis_url=str(redis_url),
                    timezone_name=timezone_name,
                )
            else:
                budget = BudgetGuard(limits=limits, price=price, timezone_name=timezone_name)
        return MultiProviderGateway(
            providers,
            budget=budget,
            timeout_seconds=float(getattr(settings, "llm_timeout_seconds", 30.0)),
            max_attempts=int(getattr(settings, "llm_max_attempts", 3)),
        )
    raise LLMGatewayError("缺少可用的 LLM 配置")


# 兼容旧测试/调用方以 SimpleNamespace 构建设置的场景。
SettingsLike = SimpleNamespace
