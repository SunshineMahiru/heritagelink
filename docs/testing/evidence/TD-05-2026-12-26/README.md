# TD-05 低置信度样本正式分档清单（2026-12-26）

> 主责/成果：成员B（P4-01 测试数据准备）；数据源：成员A 基于 v4 权重导出的逐样本预测 `../v4-per-sample-predictions-2026-12-26/`
> 模型/数据：`efficientnet_b0_se-v4` + `data/releases/2026-12-26/`（test 81 张 / validation 81 张），未改动任何图片、标签、权重或评估口径。

## 1. 分档口径

- **主字段 `confidence`**（API `sub_confidence` 口径）：按工艺头预测大类路由到对应子类分类器后的条件 softmax 最大值，与 `/infer` 返回的 `sub_type`/`sub_confidence` 一致。
- 分档阈值：`<0.6` 为 `lt_0.6`；`0.6 <= confidence < 0.8` 为 `0.6_to_0.8`；`>=0.8` 仅统计、不进入低置信度清单。
- 不混用 `joint_confidence`（评估口径完整 4 类联合概率）；本批 162 行 `predicted` 与 `joint_predicted` 完全一致。

## 2. 分档结果（v4 实测）

| 划分 | 样本数 | `<0.6`（错分） | `0.6~0.8`（错分） | `>=0.8`（错分） | 低置信度合计（进入清单） |
| --- | --- | --- | --- | --- | --- |
| test | 81 | 4（2） | 8（5） | 69（8） | 12（7 错分） |
| validation | 81 | 6（4） | 8（4） | 67（4） | 14（8 错分） |
| 合计 | 162 | 10（6） | 16（9） | 136（12） | **26（15 错分）** |

- test 的 12 张低置信度样本全部为苏绣/湘绣（含 7 张错分）；validation 的 14 张低置信度样本含 3 张工艺大类误判（均把陶瓷误判为刺绣，分布在 `0.6~0.8` 与 `<0.6`）。
- 高置信度不等于正确：test `>=0.8` 的 69 张中仍有 8 张错分；本清单用于 UI 置信度兜底 / 人工确认分支与异常场景测试，不作为准确率证明。

## 3. 文件

| 文件 | 说明 |
| --- | --- |
| `td05_low_confidence_samples.csv` | 26 行低置信度样本（test 12 + validation 14），字段：`split`、`bin`、`sample_id`、`image`、`true_craft`、`craft_pred`、`craft_confidence`、`true_sub_type`、`predicted`、`confidence`、`correct`、`joint_predicted`、`joint_confidence` |
| `summary.json` | 分档计数、错分数、`sample_id` 列表、源文件 SHA-256、口径与注意事项 |
| `README.md` | 本说明 |

## 4. 复现与核对

```bash
python data/scripts/build_td05_samples.py     # 重新生成 CSV 与 summary（校验与源 summary 分档一致）
pytest tests/data/test_td05_samples.py -q     # 分档、计数、源哈希与样本归属校验
```

原始逐样本预测见 `../v4-per-sample-predictions-2026-12-26/`（A 导出：`test_predictions.csv`、`validation_predictions.csv`、`summary.json`）与公开记录 `docs/testing/TD-05-逐样本预测概率与置信度导出记录-2026-12-26.md`。
