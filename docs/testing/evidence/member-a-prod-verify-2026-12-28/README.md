# 生产复测证据（2026-12-28，成员 A）

- 生产版本：`v1.0.15-e63535366c6b`（队长同步信息）；本目录为只读实测 JSON，由 `scripts/verify_production.py` 与 `scripts/eval_retrieval.py` 生成。
- 账号：`td_inheritor_ceramic`（测试账号，密码经环境变量传入，不落文件）。
- `production_verify.json`：
  - 通过：登录、`auth/me`、知识检索（`ids_ok=true`、`diversity_ok=true`、未降级）、市场趋势（陶瓷 6m 样本 89，demand=high）、作品列表、买家匹配（作品 2 `total=37`，证明 A-BE-01 生产闭环）、会话接口。
  - 未通过：`/health/live`、`/health/ready` 由公网返回前端 SPA HTML 而非后端探针 JSON（nginx 路由未代理到后端，待队长/运维修复，不属于 A 后端代码逻辑）。
- `retrieval_eval.json`：当前生产 31 篇库上 30 条查询集复跑 **Hit@5=1.0、MRR=0.9833**（重排上线后较 B 原记录 0.9361 提升）；知识库 81 篇入库后须重跑。
- 结论：A-BE-01 生产实测 `total=37≥1`；其余 A 整改项待队长按合并 commit + CI + 本证据复核签字，A 不自行标关闭。
