# v4 主模型逐样本预测概率 / 置信度导出（TD-05 数据源）

- 生成：2026-12-26 晚，成员A
- 模型：`model/artifacts/weights/`（`efficientnet_b0_se-v4`，`manifest.json` SHA-256 见 `summary.json` 的 `weights_manifest`）
- 数据集：`data/releases/2026-12-26/`（成员B v2；test 81 张、validation 81 张，图片与标签未改动）
- 导出命令（仓库根目录）：

```bash
backend/.venv/Scripts/python.exe -m model.evaluate.sample_predictions \
  --dataset-root . --manifest-dir data/releases/2026-12-26 \
  --weights-dir model/artifacts/weights \
  --output-dir docs/testing/evidence/v4-per-sample-predictions-2026-12-26 \
  --splits test,validation
```

## 1. 文件

| 文件 | 内容 |
| --- | --- |
| `test_predictions.csv` / `validation_predictions.csv` | 逐样本核心字段（true / predicted / confidence，便于直接筛选与填报 TD-05） |
| `test_predictions.json` / `validation_predictions.json` | 同上，JSON 数组（带类型） |
| `all_predictions.json` | 162 行合并（`split` 字段区分） |
| `summary.json` | 模型版本、权重清单哈希、置信度口径定义、两个划分的准确率/分档名单/错分列表 |

## 2. 字段口径

| 字段 | 说明 |
| --- | --- |
| `split` | `test` 或 `validation` |
| `sample_id` / `image` | 发布包中的样本标识与相对图片路径 |
| `true_craft` / `craft_pred` / `craft_confidence` | 真实工艺大类、工艺头预测大类、其 softmax 概率 |
| `true_sub_type` | 真实子类（4 类之一） |
| **`predicted`** / **`confidence`** | **推理服务 API 口径**：按 `craft_pred` 路由到对应子类分类器后的条件 softmax；`predicted` 为条件概率最大子类，`confidence` 为其概率（与 `/infer` 返回的 `sub_type` / `sub_confidence` 完全一致，也对应《工艺分类体系定义》§6 的 `sub_confidence`） |
| `correct` | `predicted == true_sub_type` |
| `joint_predicted` / `joint_confidence` | **评估口径**：完整 4 类联合概率 `P(工艺大类)×P(子类|工艺大类)` 下的 Top-1 与概率（与 `evaluate.py` Top-1/Top-2 口径一致，用于复核 0.8148） |
| `joint_correct` | `joint_predicted == true_sub_type` |
| `top2_predicted` / `top2_joint_confidence` | 联合分布第 2 名子类及概率 |
| `prob_*` | 完整 4 类联合概率（4 项之和=1） |

- 本次导出的 162 行中 `predicted` 与 `joint_predicted` 完全一致（162/162），但两个置信度在部分样本上不同（`joint_confidence` 被工艺置信度缩放）。
- **TD-05 分档建议使用主字段 `confidence`（API `sub_confidence` 口径）**：`<0.6`、`0.6 <= c < 0.8`、`>=0.8`；如需严格对应 `evaluate.py` 评估概率，可对照 `summary.json` 的 `eval_joint.confidence_bins`（两者均已给出，不混用）。

## 3. 实测汇总（v4，权重与 v4 评估一致）

| 划分 | 样本 | 准确率（API/joint 一致） | 工艺大类准确率 | `<0.6`（其中错分） | `0.6~0.8`（其中错分） | `>=0.8`（其中错分） |
| --- | --- | --- | --- | --- | --- | --- |
| test | 81 | **0.8148**（66/81） | 1.0000 | **4**（2） | **8**（5） | **69**（8） |
| validation | 81 | **0.8519**（69/81） | 0.9630（3 张工艺误判） | **6**（4） | **8**（4） | **67**（4） |

- test 15 张错分全部为苏绣/湘绣互混；validation 12 张错分含 3 张工艺大类误判（均把陶瓷误判为刺绣）。
- 置信度高不等于正确（test `>=0.8` 中仍有 8 张错分）：TD-05 低置信度样本用于 UI 兜底/人工确认分支，不应反向当作准确率证明。
- 完整分档 `sample_ids` 与错分明细见 `summary.json`；未修改任何标签、权重或评估口径。
