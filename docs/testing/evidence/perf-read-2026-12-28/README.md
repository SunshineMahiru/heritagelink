# 核心读接口性能基准（2026-12-28，B 主责）

- 脚本：`tests/performance/bench_read_endpoints.py`（只读，不写业务数据；不落盘 Token/口令）
- 命令：`HERITAGELINK_EVAL_PASSWORD=... python tests/performance/bench_read_endpoints.py --base-url https://8.166.120.59 --username td_inheritor_ceramic --samples 12 --out docs/testing/evidence/perf-read-2026-12-28/result.json --insecure`
- 结果（`result.json`）：5 个核心读接口 × 12 样本（另各 2 次预热），**全部 P95 ≤ 289.16ms**（阈值 ≤500ms）、**总错误 0（错误率 0%）**（阈值 <0.5%）：
  - 知识检索（青花瓷分水技法）P95 289.163ms；知识检索（苏绣 双面绣 针法）P95 287.851ms；市场趋势 P95 153.299ms；我的作品 P95 174.298ms；公开作品列表 P95 226.436ms。
- 说明：生产当前为 31 篇知识文档；扩库入库后需复跑一次以确认 P95 仍 ≤500ms。
