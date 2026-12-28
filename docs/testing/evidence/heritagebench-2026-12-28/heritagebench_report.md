# HeritageBench 评测汇总

- 生成时间：2026-12-28T11:04:58Z
- 说明：本文件由 `scripts/run_heritagebench.py` 根据原始评测 JSON 自动汇总，指标值未做修饰。

## 达标判定

| 指标 | 目标 | 实测 | 结果 |
| --- | --- | --- | --- |
| retrieval.hit_at_k | 0.9 | 1 | PASS |
| retrieval.mrr | 0.8 | 0.9833 | PASS |
| agent.success_rate | 0.9 | 0.9167 | PASS |
| agent.tool_accuracy | 0.9 | 0.9167 | PASS |
| model.top1_accuracy | 0.85 | 0.7901 | FAIL |
| model.embroidery_subset_top1 | 0.75 | 0.6216 | FAIL |
| model.xiang_xiu_recall | 0.7 | 0.6 | FAIL |
| calibration.test_ece_after | 0.08 | 0.0613 | PASS |

## 分项摘要

### 知识检索（Hit@K / MRR）

```json
{
  "total": 30,
  "k": 5,
  "hit_at_k": 1.0,
  "mrr": 0.9833
}
```

### 智能体任务（成功率 / 工具正确率）

```json
{
  "total": 24,
  "success_rate": 0.9167,
  "tool_accuracy": 0.9167,
  "avg_tool_tokens": 0.0,
  "elapsed_seconds": 189.87
}
```

### 子类模型（Top-1 / macro-F1 / 刺绣子群 / 湘绣召回）

```json
{
  "model_version": "efficientnet_b0_se-v5",
  "sample_count": 81,
  "top1_accuracy": 0.7901,
  "macro_f1": 0.7746,
  "top2_accuracy": 0.9753,
  "craft_accuracy": 0.963,
  "embroidery_subset_top1": 0.6216,
  "embroidery_subset_total": 37,
  "xiang_xiu_recall": 0.6,
  "per_label": {
    "blue_and_white": {
      "precision": 0.9524,
      "recall": 0.9091,
      "f1": 0.9302,
      "support": 22
    },
    "famille_rose": {
      "precision": 0.9545,
      "recall": 0.9545,
      "f1": 0.9545,
      "support": 22
    },
    "su_xiu": {
      "precision": 0.6667,
      "recall": 0.6364,
      "f1": 0.6512,
      "support": 22
    },
    "xiang_xiu": {
      "precision": 0.5294,
      "recall": 0.6,
      "f1": 0.5625,
      "support": 15
    }
  }
}
```

### 置信度校准（温度缩放 / ECE）

```json
{
  "temperature": 1.461,
  "validation_ece_before": 0.0684,
  "validation_ece_after": 0.0325,
  "test_ece_before": 0.1162,
  "test_ece_after": 0.0613,
  "test_accuracy": 0.7901
}
```
