# 模型评估报告（P2-17~P2-21）

- 模型版本：efficientnet_b0_se-v4
- 评估时间（UTC）：2026-12-26T07:07:40.442044+00:00
- 数据集清单：data\releases\2026-12-26；划分：test；样本数：81
- 子类 Top-1 准确率：0.8148；macro-F1：0.7874；Top-2 准确率（完整 4 类联合概率）：1.0；工艺大类准确率：1.0
- P0 目标（子类 Top-1 ≥ 0.8）：达标

| 子类 | precision | recall | f1 | support |
| --- | --- | --- | --- | --- |
| blue_and_white | 1.0 | 1.0 | 1.0 | 22 |
| famille_rose | 1.0 | 1.0 | 1.0 | 22 |
| su_xiu | 0.6522 | 0.6818 | 0.6667 | 22 |
| xiang_xiu | 0.5 | 0.4667 | 0.4828 | 15 |

## 混淆矩阵

| 真实 \\ 预测 | blue_and_white | famille_rose | su_xiu | xiang_xiu |
| --- | --- | --- | --- | --- |
| blue_and_white | 22 | 0 | 0 | 0 |
| famille_rose | 0 | 22 | 0 | 0 |
| su_xiu | 0 | 0 | 15 | 7 |
| xiang_xiu | 0 | 0 | 8 | 7 |

## 风格多标签辅助头（非主任务指标）

- 阈值 0.5，仅评估样本真实工艺对应的 5 个风格标签；micro-P 0.8627 / micro-R 0.8859 / micro-F1 0.8742；有正类标签 macro-F1 0.6142（支持标签 8 个，无正类标签 2 个）；exact-match 0.6296；无任何预测标签样本 0/81

| 标签 | precision | recall | f1 | support | predicted |
| --- | --- | --- | --- | --- | --- |
| ceramic:traditional_pattern | 0.9773 | 1.0 | 0.9885 | 43 | 44 |
| ceramic:modern_minimalist | 0.0 | 0.0 | 0.0 | 1 | 0 |
| ceramic:antique_replica | 0.0 | 0.0 | 0.0 | 0 | 0 |
| ceramic:artistic_innovation | 0.0 | 0.0 | 0.0 | 0 | 0 |
| ceramic:functional_ware | 0.8095 | 0.8095 | 0.8095 | 21 | 21 |
| embroidery:realistic_delicate | 0.7333 | 0.8148 | 0.7719 | 27 | 30 |
| embroidery:freehand_abstract | 0.4167 | 0.5 | 0.4545 | 10 | 12 |
| embroidery:traditional_theme | 1.0 | 1.0 | 1.0 | 37 | 37 |
| embroidery:modern_theme | 0.0 | 0.0 | 0.0 | 1 | 0 |
| embroidery:double_sided | 0.8889 | 0.8889 | 0.8889 | 9 | 9 |

## 基线 vs 主模型（测试集）

| 模型 | accuracy | macro-F1 |
| --- | --- | --- |
| 基线 baseline-hog-svm-v1 | 0.4815 | 0.4611 |
| 主模型 | 0.8148 | 0.7874 |
| 差值（主模型-基线） | 0.3333 | 0.3263 |

## 错误分析

- 错分样本数：15（错分率 0.1852）

| 真实子类 | 预测子类 | 次数 |
| --- | --- | --- |
| xiang_xiu | su_xiu | 8 |
| su_xiu | xiang_xiu | 7 |

> 说明：本报告由 `model.evaluate.evaluate` 实际推理生成；若使用合成冒烟数据，仅用于验证训练/评估链路，不作为真实数据集指标。
