# HeritageLink 评测与验收证据摘要

> 本文件由 `scripts/build_evidence_report.py` 从原始 JSON 自动汇总，请勿手工修改数字。

## 1. 知识检索评测

- 样本数：30；Top-K：5
- Hit@K：**1**；MRR：**0.9361**

## 3. 模型评测

- 模型版本：efficientnet_b0_se-v4；样本数：81
- 子类 Top-1：**0.8148**；macro-F1：**0.7874**
- Top-2：1；工艺大类准确率：1

| 子类 | precision | recall | f1 | support |
| --- | --- | --- | --- | --- |
| blue_and_white | 1 | 1 | 1 | 22 |
| famille_rose | 1 | 1 | 1 | 22 |
| su_xiu | 0.6522 | 0.6818 | 0.6667 | 22 |
| xiang_xiu | 0.5 | 0.4667 | 0.4828 | 15 |
