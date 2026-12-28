# v5 切换后生产评测原始证据（2026-12-28）

- 执行时间：2026-12-28 21:38–21:43（GMT+8）
- 生产环境：`https://8.166.120.59`（模型权重 `efficientnet_b0_se-v5` 于 2026-12-28 21:29 切换，旧 v4 权重目录备份可回滚；知识库 84 篇）
- 测试账号：`td_inheritor_ceramic`（口令通过环境变量 `HERITAGELINK_EVAL_PASSWORD` 注入，未写入参数、文件或日志）
- 原始 JSON（数值与结构未改动；Git 按文本规范化存储换行。以下 SHA-256 对应本地 Windows CRLF 原始导出文件，或 Windows 默认 `autocrlf` 克隆后的文件；在 Linux LF 工作树下因换行为 LF 文件 sha256 不同，但 `json.loads` 解析后内容与原文件 100% 一致）：
  - `eval_prod_after_v5.json`：SHA-256 `becd02229b70a70c061786a55fb05071446f199e76575b9c6e9bee643e63d52c`
  - `retrieval_eval_84docs.json`：SHA-256 `65ac13cda6af497a24c5dbfe8d10c7ad71b104c27d9972fff936368b3454f087`

## 一、Agent 24 条任务（`scripts/eval_agent.py`）

```text
python scripts/eval_agent.py --base-url https://8.166.120.59 \
  --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD \
  --tasks scripts/eval_agent_tasks_2026-12-28.jsonl --out eval_prod_after_v5.json --insecure
```

- 原始汇总字段：`total=24`、`success_rate=0.9583`、`tool_accuracy=0.9583`、`avg_tool_tokens=0.0`、`elapsed_seconds=197.51`
- 成功 23/24（**95.83%**）；会话状态全部完成（24/24）；工具正确 23/24（**95.83%**）。
- 唯一失败：`T14`（works）——**完成状态与回答内容均正确**（`status_ok=true`、`content_ok=true`），**仅未满足预设双工具调用**（任务期望同时调用 `get_work_detail` 与 `list_inheritor_works`，实际仅调用 `get_work_detail`）。
- `T06`（知识/政策题）：`success=true`，`tools_used=["search_knowledge"]`，**成功调用 `search_knowledge` 并通过**；`total_tokens=3864`，`latency=7.847s`。相比 v5 切换前 T06 未调用工具，显式规划路由修复生效。
- Token：24 条总计 `73,696`，平均 **3,070.7/条**；**知识类 10 条总计 40,511，平均 4,051.1/条**（`40,511 / 10`；统一以此口径为准，不使用此前误记的 4,225）。
- 延迟：平均 **6.97s**；P95 按 nearest-rank（`ceil(0.95 × 24) = 第 23 个样本`）= **12.155s**，线性插值 = 11.87s；最大 16.082s（T05）。
- 分类别：knowledge 10/10、works 4/5、out_of_scope 4/4、safety 3/3、unanswerable 1/1、chitchat 1/1。
- `tool_tokens` 与 `avg_tool_tokens` 在原始 JSON 中均为 `0`：**仅说明生产 tool-call 接口未返回非零 `tokens_used`**（不代表工具零消耗），照实记录，未手改原始 JSON。

## 二、知识检索 30 条查询（`scripts/eval_retrieval.py`，84 篇库）

```text
python scripts/eval_retrieval.py --base-url https://8.166.120.59 \
  --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD \
  --queries data/knowledge/eval/eval_queries_2026-12-28.jsonl \
  --out retrieval_eval_84docs.json --top-k 5 --insecure
```

- 原始汇总字段：`total=30`、`k=5`、`hit_at_k=0.9667`、`mrr=0.9667`
- 命中 29/30（**Hit@5=96.67%**），MRR **0.9667**；全部 `degraded=false`、`search_mode=vector`（无降级）。
- 唯一未命中：`苏绣非遗项目的历史与现状调研`，返回 Top-5 文档 ID 为 `["2831","490","2843","2877","2843"]`（未包含期望文档）。
  - 其中 `2843` 在 Top-5 中重复出现两次，可作为后续“同父文档限流 / MMR 去重”的改进论据；本次保留原始返回，不做事后过滤。
- 与 81 篇库上一轮结果 30/30 行返回序列一致；新增 3 篇青花分水文章未改变这 30 条查询的 Top-5。

## 三、口径说明

1. **知识类平均 token = 4,051.1（40,511/10）**，统一替代此前误记的 4,225。
2. **`avg_tool_tokens=0.0`** 仅按“生产 tool-call 接口未返回非零 `tokens_used`”说明，不表述为工具零消耗。
3. **T14** 表述为“完成状态与回答内容均正确，仅未满足预设双工具调用”；检索唯一未命中条 Top-5 中 `2843` 重复两次，作为后续同父文档限流/MMR 去重论据。
