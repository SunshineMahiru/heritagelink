# 检索评测证据（2026-12-28，B 独立复核）

- 命令：`python scripts/eval_retrieval.py --base-url https://8.166.120.59 --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD --queries data/knowledge/eval/eval_queries_2026-12-28.jsonl --out docs/testing/evidence/retrieval-eval-2026-12-28/result.json --top-k 5 --insecure`
- 查询集：`data/knowledge/eval/eval_queries_2026-12-28.jsonl`（30 条，覆盖陶瓷/刺绣/政策/规划/名录；expected_doc_ids 为生产现有 31 篇父文档 ID，按标题主题构造）。
- 结果（`result.json`，2026-12-28 实跑）：**total=30, k=5, Hit@5=1.0, MRR=0.9361**（阈值 Hit@5 ≥0.90、MRR ≥0.80，通过）。
- 说明与局限：
  - 该结果基于**生产当前 31 篇既有文档**；知识库扩充包（+50 篇，青花/粉彩/苏绣/湘绣专题）尚未生产入库，**入库后必须重跑本评测**并单独统计四子类/英文馆藏档案命中。
  - `relevance_top5_10.csv` 为 `TC-AC-05-02` 的 10 条固定查询 Top-5 导出（50 行，仅元数据，无正文）；当前 Top-1 初判：6 条相关（政策/节气/景德镇/年画/黎族/非遗工坊），4 条因现有库缺少青花/粉彩/苏绣/湘绣专题文献而错配（青花分水→景德镇彩瓷、粉彩→景德镇彩瓷、苏绣针法→黎族织绣、湘绣鬅毛针→黎族织绣），**相关性判定列保持“待非开发者盲评签字”，B 不代签**；扩库入库后需重新抽检。
- 未执行：`scripts/eval_agent.py`（会真实创建会话并消耗 LLM token，需 A/队长在生产或测试账号窗口执行并在报告回填）。
