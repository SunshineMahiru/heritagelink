# 检索评测证据（2026-12-28，B 独立复核）

- 命令：`python scripts/eval_retrieval.py --base-url https://8.166.120.59 --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD --queries data/knowledge/eval/eval_queries_2026-12-28.jsonl --out docs/testing/evidence/retrieval-eval-2026-12-28/result.json --top-k 5 --insecure`
- 查询集：`data/knowledge/eval/eval_queries_2026-12-28.jsonl`（30 条，覆盖陶瓷/刺绣/政策/规划/名录；expected_doc_ids 为生产现有 31 篇父文档 ID，按标题主题构造）。
- 结果（`result.json`，2026-12-28 实跑）：**total=30, k=5, Hit@5=1.0, MRR=0.9361**（阈值 Hit@5 ≥0.90、MRR ≥0.80，通过）。
- 说明与局限：
  - 该结果基于**生产当前 31 篇既有文档**；知识库扩充包（+50 篇，青花/粉彩/苏绣/湘绣专题）尚未生产入库，**入库后必须重跑本评测**并单独统计四子类/英文馆藏档案命中。
  - `relevance_top5_10.csv` 为 `TC-AC-05-02` 的 10 条固定查询 Top-5 导出（50 行，仅元数据，无正文）；**成员C 已于 2026-12-28 以非检索开发者视角独立完成盲评**（先落盘 50 行判定与理由、后对比 B 初判；明细见 `blind-review-C-2026-12-28/blind_scores_C_2026-12-28.csv` 与说明文档，公开 CSV 的 `relevance_judgement/reviewer/reviewed_at` 列已按 C 结果回填）：
    - C 盲评结果：**逐行相关 33/50 = 66.0%（P@5 = 0.66）**；查询级“至少 1 条相关”与 Top-1 判相关均为 **7/10**（Q02、Q05～Q10；Q01 青花分水、Q03 苏绣针法、Q04 湘绣鬅毛针三问 0 条相关，仍因现有 31 篇库缺少细分子类文献）；对照“10 条中 ≥8 条相关”的阈值 **7/10 未达**。
    - 与 B 初判对比：**查询级 Top-1 一致 9/10，分歧 1/10（Q02 粉彩 vs 青花工艺）**——B 初判错配，C 逐字读正文认为李文跃文已明确区分釉下彩/釉上彩工艺与烧成温度，判 5/5 相关；B 原 CSV 未留逐行初判值，**50 行逐行一致率不计算**，不补造 B 标签。
    - 边界：本抽检基于扩库前 31 篇文档；知识扩充包 50 篇入库（81 篇）后需重跑检索评测与相关性复评；`TC-AC-05-05` 提示注入专测仍未单独留证。
- 未执行：`scripts/eval_agent.py`（会真实创建会话并消耗 LLM token，需 A/队长在生产或测试账号窗口执行并在报告回填）。
