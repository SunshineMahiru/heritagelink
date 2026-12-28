"""智能体栈装配：把存储、工具执行器、网关、推理客户端、运行时与发布服务连接起来。

API 进程与独立 Worker 共用本装配函数，保证会话执行、分析任务与发布流程使用同一套
业务规则与事件发布器。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.agent.handlers import AgentToolHandlers
from app.agent.runtime import AgentRuntime
from app.agent.tools import ToolRegistry
from app.db.agent_store import SqlAlchemyAgentStore
from app.db.knowledge_store import SqlAlchemyKnowledgeStore
from app.db.market_store import SqlAlchemyMarketStore
from app.db.publish_store import SqlAlchemyPublishStore
from app.db.quota_store import build_task_active_counter
from app.db.session import Database
from app.db.task_store import SqlAlchemyTaskStore
from app.llm.router import BudgetContext, MultiProviderGateway, build_gateway_from_settings_v2
from app.services.agent import AgentService
from app.services.analysis import AnalysisService
from app.services.inference import HttpInferenceClient, MissingInferenceClient
from app.services.knowledge import KnowledgeService
from app.services.market import MarketService
from app.services.publish import PublishService
from app.services.quota import TaskQuotaService
from app.services.tasks import TaskService
from app.services.ws_events import WsEventPublisher
from app.worker.runner import RedisStreamTaskQueue

_UNSET = object()


@dataclass
class AgentStack:
    store: SqlAlchemyAgentStore
    publish_store: SqlAlchemyPublishStore
    publish_service: PublishService
    market_service: MarketService
    knowledge_service: KnowledgeService
    handlers: AgentToolHandlers
    registry: ToolRegistry
    runtime: AgentRuntime
    agent_service: AgentService
    task_service: TaskService
    task_store: SqlAlchemyTaskStore
    analysis_service: AnalysisService
    task_queue: RedisStreamTaskQueue | None = None
    llm: Any | None = None


def _build_llm(settings: Any) -> Any | None:
    try:
        if getattr(settings, "llm_providers_json", None):
            return build_gateway_from_settings_v2(settings)
        if getattr(settings, "llm_base_url", None) and getattr(settings, "llm_api_key", None):
            from app.llm.gateway import build_gateway_from_settings

            return build_gateway_from_settings(settings)
    except Exception:  # noqa: BLE001 - 网关配置缺失时按文本模型不可用降级
        return None
    return None


def build_agent_stack(
    *,
    settings: Any,
    database: Database,
    storage: Any | None = None,
    publisher: WsEventPublisher | None = None,
    clock: Callable[[], datetime] | None = None,
    llm: Any = _UNSET,
    inference: Any = _UNSET,
    publish_service: PublishService | None = None,
    limiter: Any | None = None,
    metrics: Any | None = None,
) -> AgentStack:
    from app.services.ws_events import build_event_bus
    from app.storage.objects import build_object_storage

    resolved_clock = clock or (lambda: datetime.now(UTC))
    task_quota = TaskQuotaService(limiter, build_task_active_counter(database)) if limiter is not None else None
    object_storage = storage or build_object_storage(settings)
    event_publisher = publisher or WsEventPublisher(build_event_bus(settings), clock=resolved_clock)
    url_signer = object_storage.sign_stored_url

    store = SqlAlchemyAgentStore(database)
    publish_store = SqlAlchemyPublishStore(database)
    market_store = SqlAlchemyMarketStore(database)
    market_service = MarketService(market_store, clock=resolved_clock, url_signer=url_signer)
    from app.services.embedding import build_embedder

    knowledge_service = KnowledgeService(
        SqlAlchemyKnowledgeStore(database),
        embedder=build_embedder(settings),
        clock=resolved_clock,
    )
    resolved_publish_service = publish_service or PublishService(
        publish_store,
        app_base_url=settings.app_base_url,
        clock=resolved_clock,
    )

    resolved_llm = _build_llm(settings) if llm is _UNSET else llm
    budget_factory: Callable[[int, int | None], Any] | None = None
    if isinstance(resolved_llm, MultiProviderGateway):
        budget_factory = lambda user_id, session_id: BudgetContext(  # noqa: E731
            session_id=str(session_id) if session_id is not None else None,
            user_id=user_id,
        )
    if inference is _UNSET:
        if getattr(settings, "inference_base_url", None):
            resolved_inference: Any = HttpInferenceClient(
                base_url=settings.inference_base_url,
                timeout_seconds=float(getattr(settings, "inference_timeout_seconds", 25.0)),
                internal_token=getattr(settings, "inference_api_token", None),
            )
        else:
            resolved_inference = MissingInferenceClient()
    else:
        resolved_inference = inference

    handlers = AgentToolHandlers(
        works=store,
        market=market_service,
        knowledge=knowledge_service,
        inference=resolved_inference,
        llm=resolved_llm,
        agent_data=store,
        publish_data=publish_store,
        publish=resolved_publish_service,
        storage=object_storage,
        url_signer=url_signer,
        budget_context_factory=budget_factory,
        clock=resolved_clock,
        metrics=metrics,
    )
    registry = ToolRegistry.with_default_contracts()
    handlers.register(registry)
    task_store = SqlAlchemyTaskStore(database)
    runtime = AgentRuntime(
        store,
        registry,
        event_publisher,
        publish_store=publish_store,
        market_service=market_service,
        handlers=handlers,
        clock=resolved_clock,
        task_store=task_store,
        preference_memory_enabled=getattr(settings, "agent_preference_memory_enabled", True),
    )
    agent_service = AgentService(
        store,
        runtime,
        publisher=event_publisher,
        clock=resolved_clock,
        quota=task_quota,
        task_store=task_store,
    )
    resolved_publish_service.bind_session_starter(agent_service)

    task_service = TaskService(task_store, clock=resolved_clock)
    task_queue = RedisStreamTaskQueue(settings.redis_url) if getattr(settings, "redis_url", None) else None

    async def enqueue(task_id: int) -> None:
        if task_queue is not None:
            await task_queue.publish(task_id)

    analysis_service = AnalysisService(
        store,
        task_service,
        task_store,
        enqueue=enqueue,
        clock=resolved_clock,
        quota=task_quota,
        url_signer=url_signer,
    )
    return AgentStack(
        store=store,
        publish_store=publish_store,
        publish_service=resolved_publish_service,
        market_service=market_service,
        knowledge_service=knowledge_service,
        handlers=handlers,
        registry=registry,
        runtime=runtime,
        agent_service=agent_service,
        task_service=task_service,
        task_store=task_store,
        analysis_service=analysis_service,
        task_queue=task_queue,
        llm=resolved_llm,
    )
