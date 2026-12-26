"""知识检索工具字段映射测试（IL6638）：chunk_id 与 doc_id 区分、query_version 反映真实检索通道。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.agent.handlers import AgentToolHandlers
from app.agent.tools import ToolContext


class _KnowledgePort:
    def __init__(self, response: dict) -> None:
        self.response = response
        self.calls: list[dict] = []

    async def search(self, principal, **kwargs):
        self.calls.append(kwargs)
        return self.response

    async def get_doc(self, principal, doc_id):  # pragma: no cover - 本测试不使用
        raise AssertionError("not used")


def _handlers(knowledge: _KnowledgePort) -> AgentToolHandlers:
    return AgentToolHandlers(
        works=SimpleNamespace(),
        market=SimpleNamespace(),
        knowledge=knowledge,
        inference=SimpleNamespace(),
        llm=None,
        agent_data=SimpleNamespace(),
        publish_data=SimpleNamespace(),
        publish=None,
    )


def test_search_knowledge_returns_true_chunk_and_doc_ids() -> None:
    knowledge = _KnowledgePort(
        {
            "items": [
                {
                    "doc_id": 57,
                    "chunk_id": 57,
                    "parent_doc_id": 12,
                    "chunk_index": 2,
                    "title": "青花瓷分水技法",
                    "snippet": "分水技法片段",
                    "source": "测试资料",
                    "source_url": "https://example.com/doc/12",
                    "similarity": 0.88,
                }
            ],
            "total": 1,
            "degraded": False,
            "search_mode": "vector",
            "query_version": "vec-v1",
        }
    )
    handlers = _handlers(knowledge)
    result = asyncio.run(
        handlers.search_knowledge(
            ToolContext(user_id=1, role="inheritor"), {"query": "分水技法", "top_k": 3}
        )
    )

    item = result["results"][0]
    assert item["doc_id"] == 12  # 原文档 ID
    assert item["chunk_id"] == 57  # 分块主键，与文档 ID 区分
    assert item["chunk_index"] == 2
    assert item["search_mode"] == "vector"
    assert result["degraded"] is False
    assert result["search_mode"] == "vector"
    assert result["query_version"] == "vec-v1"


def test_search_knowledge_keyword_degrade_reports_keyword_version() -> None:
    knowledge = _KnowledgePort(
        {
            "items": [
                {
                    "doc_id": 3,
                    "parent_doc_id": 2,
                    "chunk_index": 0,
                    "title": "苏绣针法",
                    "snippet": "劈丝片段",
                    "source": "测试资料",
                    "similarity": 0.6,
                }
            ],
            "total": 1,
            "degraded": True,
        }
    )
    result = asyncio.run(
        _handlers(knowledge).search_knowledge(
            ToolContext(user_id=1, role="inheritor"), {"query": "劈丝"}
        )
    )

    assert result["degraded"] is True
    assert result["search_mode"] == "keyword"
    assert result["query_version"] == "kw-v1"
    assert result["items"][0]["chunk_id"] == 3
    assert result["items"][0]["doc_id"] == 2
