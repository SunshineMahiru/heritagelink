"""智能体工具契约与状态机测试（P3-05/06/08）。"""

from __future__ import annotations

import asyncio

import pytest

from app.agent.graph import (
    END,
    GraphInterrupt,
    InMemoryCheckpointer,
    StateGraph,
    build_analysis_graph,
    build_copywriting_graph,
    build_market_match_graph,
)
from app.agent.tools import (
    ToolContext,
    ToolContract,
    ToolError,
    ToolRegistry,
    validate_arguments,
)


def test_default_tool_contracts_and_specs() -> None:
    registry = ToolRegistry.with_default_contracts()
    contracts = registry.contracts()
    assert [contract.name for contract in contracts] == sorted(
        [
            "analyze_work_image",
            "search_knowledge",
            "generate_suggestions",
            "query_market_trend",
            "match_buyers",
            "calculate_pricing",
            "generate_copywriting",
            "publish_work",
            "get_work_detail",
            "list_inheritor_works",
        ]
    )
    assert len(registry.tool_specs()) == 10
    assert all(spec["type"] == "function" for spec in registry.tool_specs())
    analyze = registry.contract("analyze_work_image")
    assert analyze.requires_inheritor is True
    assert analyze.parameters["additionalProperties"] is False


def test_tool_argument_validation() -> None:
    registry = ToolRegistry.with_default_contracts()
    contract = registry.contract("query_market_trend")
    validate_arguments(contract, {"craft_type": "ceramic", "time_range": "6m"})
    for bad in (
        {},
        {"craft_type": "jade"},
        {"craft_type": "ceramic", "unknown": 1},
        {"craft_type": "ceramic", "time_range": "24m"},
    ):
        with pytest.raises(ToolError) as exc_info:
            validate_arguments(contract, bad)
        assert exc_info.value.code == "INVALID_ARGUMENTS"
        assert exc_info.value.retryable is False

    pricing = registry.contract("calculate_pricing")
    validate_arguments(pricing, {"work_id": 1, "material_cost": 10.5, "hours_spent": 2})
    with pytest.raises(ToolError):
        validate_arguments(pricing, {"work_id": True})


def test_registry_execute_permissions_and_errors() -> None:
    registry = ToolRegistry.with_default_contracts()

    async def detail_handler(context: ToolContext, arguments: dict) -> dict:
        return {"work_id": arguments["work_id"], "owner": context.user_id}

    registry.register_handler("get_work_detail", detail_handler)
    context = ToolContext(user_id=1, role="inheritor")
    result = asyncio.run(registry.execute("get_work_detail", {"work_id": 7}, context))
    assert result.output == {"work_id": 7, "owner": 1}

    with pytest.raises(ToolError) as exc_info:
        asyncio.run(registry.execute("analyze_work_image", {"work_id": 7}, ToolContext(user_id=3, role="buyer")))
    assert exc_info.value.code == "FORBIDDEN"

    with pytest.raises(ToolError) as exc_info:
        asyncio.run(registry.execute("analyze_work_image", {"work_id": 7}, context))
    assert exc_info.value.code == "TOOL_NOT_IMPLEMENTED"

    with pytest.raises(ToolError) as exc_info:
        asyncio.run(registry.execute("no_such_tool", {}, context))
    assert exc_info.value.code == "TOOL_NOT_FOUND"

    registry.register_contract(
        ToolContract(
            name="slow_tool",
            description="slow",
            parameters={"type": "object", "properties": {}, "required": []},
            timeout_seconds=0.01,
        )
    )

    async def slow(context: ToolContext, arguments: dict) -> dict:
        await asyncio.sleep(0.2)
        return {}

    registry.register_handler("slow_tool", slow)
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(registry.execute("slow_tool", {}, context))
    assert exc_info.value.code == "TOOL_TIMEOUT"
    assert exc_info.value.retryable is True


def test_state_graph_sequential_retry_and_permanent_failure() -> None:
    calls = {"flaky": 0, "ok": 0}

    async def load(state: dict) -> dict:
        return {**state, "loaded": True}

    async def flaky(state: dict) -> dict:
        calls["flaky"] += 1
        if calls["flaky"] < 3:
            raise ToolError("TOOL_TIMEOUT", "临时超时", retryable=True)
        return {**state, "analyzed": True}

    async def finish(state: dict) -> dict:
        calls["ok"] += 1
        return {**state, "done": True}

    graph = StateGraph(name="test")
    graph.add_node("load", load).add_node("flaky", flaky).add_node("finish", finish)
    graph.set_entry("load").add_edge("load", "flaky").add_edge("flaky", "finish").add_edge("finish", END)

    state = asyncio.run(graph.run({}))
    assert state["status"] == "completed"
    assert state["visited"] == ["load", "flaky", "finish"]
    assert state["done"] is True
    assert calls == {"flaky": 3, "ok": 1}

    async def always_permanent(state: dict) -> dict:
        raise ToolError("FORBIDDEN", "无权限", retryable=False)

    graph2 = StateGraph(name="perm")
    graph2.add_node("deny", always_permanent).set_entry("deny").add_edge("deny", END)
    failed = asyncio.run(graph2.run({}))
    assert failed["status"] == "failed"
    assert failed["error"] == {"code": "FORBIDDEN", "message": "无权限"}
    assert failed["attempts"] == 1

    async def always_retryable(state: dict) -> dict:
        raise ToolError("UPSTREAM", "上游失败", retryable=True)

    graph3 = StateGraph(name="retry_limit")
    graph3.add_node("upstream", always_retryable).set_entry("upstream").add_edge("upstream", END)
    exhausted = asyncio.run(graph3.run({}))
    assert exhausted["status"] == "failed"
    assert exhausted["attempts"] == 3
    assert exhausted["error"]["code"] == "UPSTREAM"


def test_state_graph_interrupt_and_resume_only_for_matching_handlers() -> None:
    async def load(state: dict) -> dict:
        return {**state, "work_id": 1, "material_cost": 100}

    async def await_input(state: dict) -> dict:
        human = state.get("human_input")
        if human is None:
            raise GraphInterrupt("请确认材料成本与工时", {"work_id": 1})
        if human == "reject":
            raise ToolError("HUMAN_REJECTED", "用户拒绝", retryable=False)
        return {**state, "hours_spent": human["hours_spent"], "confirmed": True}

    async def price(state: dict) -> dict:
        return {**state, "quoted": True}

    graph = StateGraph(name="pricing")
    graph.add_node("load", load).add_node("await_input", await_input).add_node("price", price)
    graph.set_entry("load").add_edge("load", "await_input").add_edge("await_input", "price").add_edge("price", END)

    async def scenario() -> None:
        checkpointer = InMemoryCheckpointer()
        waiting = await graph.run({"session_id": "s1"}, session_id="s1", checkpointer=checkpointer)
        assert waiting["status"] == "waiting_input"
        assert waiting["interrupt"]["node"] == "await_input"
        assert waiting["interrupt"]["question"] == "请确认材料成本与工时"
        assert waiting["visited"] == ["load"]
        saved = await checkpointer.load("s1")
        assert saved is not None and saved["status"] == "waiting_input"

        resumed = await graph.resume("s1", {"hours_spent": 10}, checkpointer=checkpointer)
        assert resumed["status"] == "completed"
        assert resumed["hours_spent"] == 10
        assert resumed["quoted"] is True
        assert resumed["visited"] == ["load", "await_input", "price"]

        rejected = await graph.run({"session_id": "s2"}, session_id="s2", checkpointer=checkpointer)
        assert rejected["status"] == "waiting_input"
        final = await graph.resume("s2", "reject", checkpointer=checkpointer)
        assert final["status"] == "failed"
        assert final["error"]["code"] == "HUMAN_REJECTED"

    asyncio.run(scenario())


def test_three_p0_graph_builders_and_missing_node() -> None:
    async def passthrough(state: dict) -> dict:
        return {**state, "steps": [*state.get("steps", []), "step"]}

    names = ["load_context", "analyze_image", "search_knowledge", "generate_report"]
    analysis = build_analysis_graph({name: passthrough for name in names})
    result = asyncio.run(analysis.run({}))
    assert result["status"] == "completed"
    assert result["visited"] == names

    market_names = [
        "load_context",
        "query_market",
        "match_buyers",
        "collect_pricing_inputs",
        "calculate_pricing",
        "await_confirmation",
    ]
    market = build_market_match_graph({name: passthrough for name in market_names})
    assert asyncio.run(market.run({}))["visited"] == market_names

    copy_names = ["load_context", "generate_drafts", "await_confirmation"]
    copywriting = build_copywriting_graph({name: passthrough for name in copy_names})
    assert asyncio.run(copywriting.run({}))["visited"] == copy_names

    # 未注入的节点执行时明确失败，不静默跳过
    unbound = build_copywriting_graph({})
    failed = asyncio.run(unbound.run({}))
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "NODE_NOT_BOUND"
