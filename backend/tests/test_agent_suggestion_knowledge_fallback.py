"""建议生成知识检索子类过滤为空时回退到工艺大类的回归测试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import app.agent.handlers as hmod

HandlerCls = next(v for v in vars(hmod).values() if isinstance(v, type) and hasattr(v, "_fetch_suggestion_knowledge"))


class _FakeKnowledge:
    def __init__(self, items_by_sub: dict) -> None:
        self._items_by_sub = items_by_sub
        self.calls: list[str | None] = []

    async def search(self, principal, *, query, craft_type=None, sub_type=None, doc_type=None, top_k=5):
        self.calls.append(sub_type)
        return {"items": self._items_by_sub.get(sub_type, []), "degraded": False}


def _analysis(sub_type: str | None = "blue_and_white") -> SimpleNamespace:
    return SimpleNamespace(craft_type_pred="ceramic", sub_type_pred=sub_type)


def test_fallback_to_craft_only_when_sub_type_filter_returns_empty() -> None:
    inst = HandlerCls.__new__(HandlerCls)
    fake = _FakeKnowledge(
        {
            "blue_and_white": [],
            None: [{"doc_id": 11, "chunk_id": 22, "title": "青花瓷工艺", "snippet": "分水要点", "source": "ihchina"}],
        }
    )
    inst._knowledge = fake
    knowledge, degraded = asyncio.run(inst._fetch_suggestion_knowledge(_analysis()))
    assert fake.calls == ["blue_and_white", None]
    assert len(knowledge) == 1 and knowledge[0]["doc_id"] == 11 and knowledge[0]["chunk_id"] == 22
    assert degraded is False


def test_no_fallback_when_sub_type_filter_has_results() -> None:
    inst = HandlerCls.__new__(HandlerCls)
    fake = _FakeKnowledge(
        {
            "blue_and_white": [{"doc_id": 7, "chunk_id": 8, "title": "青花", "snippet": "钴料", "source": "x"}],
            None: [{"doc_id": 11, "title": "其他", "snippet": "泛", "source": "y"}],
        }
    )
    inst._knowledge = fake
    knowledge, _ = asyncio.run(inst._fetch_suggestion_knowledge(_analysis()))
    assert fake.calls == ["blue_and_white"]
    assert len(knowledge) == 1 and knowledge[0]["doc_id"] == 7
