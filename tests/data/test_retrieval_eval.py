"""检索评测脚本指标计算测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "eval_retrieval.py"
_SPEC = importlib.util.spec_from_file_location("eval_retrieval", _MODULE_PATH)
assert _SPEC and _SPEC.loader
eval_retrieval = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(eval_retrieval)


def test_compute_metrics_hit_and_mrr() -> None:
    rows = [
        {"query": "q1", "expected_doc_ids": [2], "returned_doc_ids": ["1", "2", "3"]},
        {"query": "q2", "expected_doc_ids": [9], "returned_doc_ids": ["1", "2"]},
        {"query": "q3", "expected_doc_ids": [5], "returned_doc_ids": ["5"]},
    ]
    result = eval_retrieval.compute_metrics(rows, k=2)
    assert result["total"] == 3
    assert result["hit_at_k"] == 0.6667
    assert result["mrr"] == round((0.5 + 0.0 + 1.0) / 3, 4)
    assert result["details"][1]["hit"] is False
