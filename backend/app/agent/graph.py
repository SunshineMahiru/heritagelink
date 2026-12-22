"""智能体状态机编排骨架（P3-05 / P3-08）。

提供最小可运行的状态图引擎：
- 节点函数接收并返回状态字典；边按固定顺序或条件函数跳转；
- 节点初次执行 + 最多重试 2 次（仅对 retryable 的 ``ToolError`` 重试，退避可注入）；
- 节点可抛出 ``GraphInterrupt`` 进入人工确认等待态（interrupt），保存检查点后返回；
  ``resume`` 携带人工输入从同一节点继续执行；
- 检查点通过 ``Checkpointer`` 协议保存（内存实现用于测试，部署接 PostgresSaver）。

三个 P0 状态图（作品分析 / 市场匹配 / 文案生成）由 ``build_*_graph`` 定义节点顺序，
具体节点执行器在联调阶段注入真实工具与模型调用（P3-28）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.agent.tools import MAX_RETRIES_PER_NODE, ToolError

END = "__end__"
NodeHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
EdgeResolver = Callable[[dict[str, Any]], str]


class GraphInterrupt(Exception):
    """节点需要人工确认/补充输入时抛出；引擎保存检查点并进入 waiting 状态。"""

    def __init__(self, question: str, payload: dict[str, Any] | None = None) -> None:
        super().__init__(question)
        self.question = question
        self.payload = payload or {}


class Checkpointer(Protocol):
    async def save(self, session_id: str, state: dict[str, Any]) -> None: ...

    async def load(self, session_id: str) -> dict[str, Any] | None: ...


class InMemoryCheckpointer:
    def __init__(self) -> None:
        self._states: dict[str, dict[str, Any]] = {}

    async def save(self, session_id: str, state: dict[str, Any]) -> None:
        self._states[session_id] = dict(state)

    async def load(self, session_id: str) -> dict[str, Any] | None:
        state = self._states.get(session_id)
        return dict(state) if state is not None else None


@dataclass
class Node:
    name: str
    handler: NodeHandler
    max_retries: int = MAX_RETRIES_PER_NODE


@dataclass
class StateGraph:
    name: str
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: dict[str, str | EdgeResolver] = field(default_factory=dict)
    entry: str | None = None

    def add_node(self, name: str, handler: NodeHandler, *, max_retries: int = MAX_RETRIES_PER_NODE) -> StateGraph:
        self.nodes[name] = Node(name=name, handler=handler, max_retries=max_retries)
        return self

    def add_edge(self, source: str, target: str | EdgeResolver) -> StateGraph:
        self.edges[source] = target
        return self

    def set_entry(self, name: str) -> StateGraph:
        self.entry = name
        return self

    async def run(
        self,
        state: dict[str, Any],
        *,
        session_id: str | None = None,
        checkpointer: Checkpointer | None = None,
        retry_backoff_seconds: float = 0.0,
    ) -> dict[str, Any]:
        if self.entry is None:
            raise ValueError("状态图缺少入口节点")
        state = dict(state)
        state.setdefault("status", "running")
        state.setdefault("visited", [])
        state["next_node"] = state.get("next_node") or self.entry
        state.pop("interrupt", None)
        state.pop("error", None)
        return await self._execute(
            state,
            session_id=session_id,
            checkpointer=checkpointer,
            retry_backoff_seconds=retry_backoff_seconds,
        )

    async def resume(
        self,
        session_id: str,
        human_input: Any,
        *,
        checkpointer: Checkpointer,
        retry_backoff_seconds: float = 0.0,
    ) -> dict[str, Any]:
        state = await checkpointer.load(session_id)
        if state is None:
            raise ValueError(f"未找到会话检查点：{session_id}")
        state["human_input"] = human_input
        state["status"] = "running"
        state.pop("interrupt", None)
        return await self._execute(
            state,
            session_id=session_id,
            checkpointer=checkpointer,
            retry_backoff_seconds=retry_backoff_seconds,
        )

    async def _execute(
        self,
        state: dict[str, Any],
        *,
        session_id: str | None,
        checkpointer: Checkpointer | None,
        retry_backoff_seconds: float,
    ) -> dict[str, Any]:
        while True:
            current = state.get("next_node")
            if current in (None, END):
                state["status"] = "completed" if state.get("status") != "failed" else "failed"
                state["next_node"] = END
                if checkpointer is not None and session_id is not None:
                    await checkpointer.save(session_id, state)
                return state
            node = self.nodes.get(current)
            if node is None:
                return await self._fail(state, session_id, checkpointer, f"未知节点：{current}", "GRAPH_NODE_MISSING")
            attempts = 0
            while True:
                attempts += 1
                try:
                    result = await node.handler(state)
                except GraphInterrupt as interrupt:
                    state["status"] = "waiting_input"
                    state["interrupt"] = {
                        "node": current,
                        "question": interrupt.question,
                        "payload": interrupt.payload,
                    }
                    state["next_node"] = current
                    if checkpointer is not None and session_id is not None:
                        await checkpointer.save(session_id, state)
                    return state
                except ToolError as exc:
                    if not exc.retryable or attempts > node.max_retries:
                        state["attempts"] = attempts
                        return await self._fail(state, session_id, checkpointer, exc.message, exc.code)
                    if retry_backoff_seconds > 0:
                        await asyncio.sleep(retry_backoff_seconds * attempts)
                    continue
                except Exception as exc:  # noqa: BLE001 - 非工具错误视为不可重试节点失败
                    state["attempts"] = attempts
                    return await self._fail(state, session_id, checkpointer, str(exc), "GRAPH_NODE_ERROR")
                state = dict(result) if result is not None else state
                break
            state.setdefault("visited", []).append(current)
            state["attempts"] = attempts
            edge = self.edges.get(current)
            if callable(edge):
                nxt = edge(state)
            else:
                nxt = edge or END
            state["next_node"] = nxt

    @staticmethod
    async def _fail(
        state: dict[str, Any],
        session_id: str | None,
        checkpointer: Checkpointer | None,
        message: str,
        code: str,
    ) -> dict[str, Any]:
        state["status"] = "failed"
        state["error"] = {"code": code, "message": message}
        state["next_node"] = END
        if checkpointer is not None and session_id is not None:
            await checkpointer.save(session_id, state)
        return state


def bind_sequential(graph: StateGraph, nodes: Mapping[str, NodeHandler], order: list[str]) -> StateGraph:
    """按给定顺序绑定节点与固定边；缺少的节点在执行时进入失败态并给出缺失节点名。"""

    for node_name in order:
        handler = nodes.get(node_name)
        if handler is None:

            async def missing(state: dict[str, Any], _name: str = node_name) -> dict[str, Any]:
                raise ToolError("NODE_NOT_BOUND", f"状态机节点尚未接入执行器：{_name}")

            handler = missing
        graph.add_node(node_name, handler)
    graph.set_entry(order[0])
    for current, nxt in zip(order, order[1:], strict=False):
        graph.add_edge(current, nxt)
    graph.add_edge(order[-1], END)
    return graph


ANALYSIS_NODES = ["load_context", "analyze_image", "search_knowledge", "generate_report"]
MARKET_MATCH_NODES = [
    "load_context",
    "query_market",
    "match_buyers",
    "collect_pricing_inputs",
    "calculate_pricing",
    "await_confirmation",
]
COPYWRITING_NODES = ["load_context", "generate_drafts", "await_confirmation"]


def build_analysis_graph(nodes: Mapping[str, NodeHandler]) -> StateGraph:
    """作品分析 StateGraph：上下文 → 图像分析 → 知识检索 → 建议生成。"""

    graph = StateGraph(name="analysis")
    bind_sequential(graph, nodes, ANALYSIS_NODES)
    return graph


def build_market_match_graph(nodes: Mapping[str, NodeHandler]) -> StateGraph:
    """市场匹配 StateGraph：趋势 → 匹配买家 → 补充定价输入(interrupt) → 定价 → 人工确认(interrupt)。"""

    graph = StateGraph(name="market_match")
    bind_sequential(graph, nodes, MARKET_MATCH_NODES)
    return graph


def build_copywriting_graph(nodes: Mapping[str, NodeHandler]) -> StateGraph:
    """文案生成 StateGraph：上下文 → 生成多版草稿 → 人工确认(interrupt)。"""

    graph = StateGraph(name="copywriting")
    bind_sequential(graph, nodes, COPYWRITING_NODES)
    return graph
