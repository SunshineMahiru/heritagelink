"""统一“三证合一”证据信封：图像证据、知识证据与规则证据。

前端可在不改变既有字段的前提下，直接读取响应顶层的 ``evidence`` 字段展开
图（Grad-CAM/VL）—文（父文档+分块引用）—公式（评分/定价/匹配规则）依据；
既有字段保持兼容，避免破坏现有页面与测试。
"""

from __future__ import annotations

from typing import Any


def build_evidence(
    *,
    image: dict[str, Any] | None = None,
    knowledge: list[dict[str, Any]] | None = None,
    rule: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """组装统一证据信封；未提供的证据类型返回 None/空列表而不省略键。"""

    return {
        "image_evidence": image,
        "knowledge_evidence": list(knowledge or []),
        "rule_evidence": rule,
    }


def knowledge_evidence_from_suggestions(suggestions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """从建议条目里的知识库引用提取去重后的知识证据列表（按 doc_id/chunk_id）。"""

    seen: set[tuple[Any, Any]] = set()
    items: list[dict[str, Any]] = []
    for suggestion in suggestions or []:
        if not isinstance(suggestion, dict):
            continue
        reference = suggestion.get("reference")
        if not isinstance(reference, dict):
            continue
        doc_id = reference.get("doc_id")
        chunk_id = reference.get("chunk_id")
        key = (doc_id, chunk_id)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "doc_id": doc_id,
                "chunk_id": chunk_id,
                "title": reference.get("title"),
                "source": reference.get("source"),
            }
        )
    return items
