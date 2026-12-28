# 模型评估报告（P2-17~P2-21）

- 模型版本：efficientnet_b0_se-v5
- 评估时间（UTC）：2026-12-28T10:51:39.068068+00:00
- 数据集清单：data\releases\2026-12-28；划分：test；样本数：81
- 子类 Top-1 准确率：0.7901；macro-F1：0.7746；Top-2 准确率（完整 4 类联合概率）：0.9753；工艺大类准确率：0.963
- P0 目标（子类 Top-1 ≥ 0.8）：未达标（按 R-07/RSK-03 如实报告，不调整口径）

| 子类 | precision | recall | f1 | support |
| --- | --- | --- | --- | --- |
| blue_and_white | 0.9524 | 0.9091 | 0.9302 | 22 |
| famille_rose | 0.9545 | 0.9545 | 0.9545 | 22 |
| su_xiu | 0.6667 | 0.6364 | 0.6512 | 22 |
| xiang_xiu | 0.5294 | 0.6 | 0.5625 | 15 |

## 混淆矩阵

| 真实 \\ 预测 | blue_and_white | famille_rose | su_xiu | xiang_xiu |
| --- | --- | --- | --- | --- |
| blue_and_white | 20 | 1 | 0 | 1 |
| famille_rose | 0 | 21 | 1 | 0 |
| su_xiu | 1 | 0 | 14 | 7 |
| xiang_xiu | 0 | 0 | 6 | 9 |

## 风格多标签辅助头（非主任务指标）

- 阈值 0.5，仅评估样本真实工艺对应的 5 个风格标签；micro-P 0.8403 / micro-R 0.8403 / micro-F1 0.8403；全量 10 标签 macro-F1 0.4587；有正类标签 macro-F1 0.6553（支持标签 7 个，无正类标签 3 个）；exact-match 0.642；无任何预测标签样本 4/81

| 标签 | precision | recall | f1 | support | predicted |
| --- | --- | --- | --- | --- | --- |
| ceramic:traditional_pattern | 0.9756 | 0.9302 | 0.9524 | 43 | 41 |
| ceramic:modern_minimalist | 0.0 | 0.0 | 0.0 | 1 | 0 |
| ceramic:antique_replica | 0.0 | 0.0 | 0.0 | 0 | 0 |
| ceramic:artistic_innovation | 0.0 | 0.0 | 0.0 | 0 | 0 |
| ceramic:functional_ware | 0.9286 | 0.7647 | 0.8387 | 17 | 14 |
| embroidery:realistic_delicate | 0.9167 | 0.7333 | 0.8148 | 30 | 24 |
| embroidery:freehand_abstract | 0.2667 | 0.5714 | 0.3636 | 7 | 15 |
| embroidery:traditional_theme | 1.0 | 0.973 | 0.9863 | 37 | 36 |
| embroidery:modern_theme | 0.0 | 0.0 | 0.0 | 0 | 4 |
| embroidery:double_sided | 0.6 | 0.6667 | 0.6316 | 9 | 10 |

## 错误分析

- 错分样本数：17（错分率 0.2099）

| 真实子类 | 预测子类 | 次数 |
| --- | --- | --- |
| su_xiu | xiang_xiu | 7 |
| xiang_xiu | su_xiu | 6 |
| blue_and_white | famille_rose | 1 |
| blue_and_white | xiang_xiu | 1 |
| famille_rose | su_xiu | 1 |
| su_xiu | blue_and_white | 1 |

> 说明：本报告由 `model.evaluate.evaluate` 实际推理生成；若使用合成冒烟数据，仅用于验证训练/评估链路，不作为真实数据集指标。
