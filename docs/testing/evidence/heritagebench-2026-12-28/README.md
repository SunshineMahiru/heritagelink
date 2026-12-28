# HeritageBench 首轮汇总证据（2026-12-28，成员 A）

- 输入：
  - 检索：生产 31 篇库 30 条查询，`Hit@5=1.0、MRR=0.9833`（见 `../member-a-prod-verify-2026-12-28/retrieval_eval.json`）
  - 智能体：生产 `td_inheritor_ceramic` 24 条任务集实跑（`agent_eval.json`），成功率 **0.9167（22/24）**、工具正确率 **0.9167**；T06 政策问题未调 `search_knowledge`、T14 仅调 `get_work_detail`；平均 token 2950.5、P95 延迟 11.38s
  - 模型：v3 清洗数据重训 v5（`../v3-retrain-2026-12-28/model_evaluation.json`），测试 Top-1 0.7901、刺绣子群 0.6216、湘绣召回 0.60
  - 校准：`../v3-retrain-2026-12-28/calibration_metrics.json`，T=1.461，测试 ECE 0.1162→0.0613
- 达标判定（`heritagebench_summary.json`，8 项中 5 项 PASS / 3 项 FAIL）：
  - PASS：检索 Hit@5、MRR，Agent 成功率、工具正确率，ECE
  - FAIL：模型 Top-1（0.7901 < 0.85）、刺绣子群 Top-1（0.6216 < 0.75）、湘绣召回（0.60 < 0.70）——如实记录，未调口径
- 复跑：`python scripts/run_heritagebench.py --reuse-retrieval ... --reuse-agent ... --model-evaluation ... --calibration ... --out-dir ...`
