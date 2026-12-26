# tests/fault_injection — 架构验证与故障注入（P4-16）

对应测试计划 4.9 / 4.10、系统架构设计 10.1 与智能体方案 EV-03 / EV-10 / EV-11。
本目录提供**可重复执行**的故障注入用例：使用真实 `TaskService` / `TaskWorker` / `WorkerRuntime`、
真实认证服务、知识库服务、大模型网关与市场服务，配合内存 `TaskStore`、可注入故障的队列与
`httpx.MockTransport`，不依赖真实 PostgreSQL / Redis，也不产生真实外部调用与费用。

## 运行

在仓库根目录执行（需要 `backend` 的 dev 依赖，见 `backend/pyproject.toml`）：

```bash
pytest tests/fault_injection
```

## 场景矩阵与用例映射

| 编号 | 场景 | 注入方式（本套件） | 预期与断言 | 用例 |
| --- | --- | --- | --- | --- |
| FI-01 | 创建任务后强制终止 Worker，再重启 | 认领后不写结果、不释放租约；推进时钟越过租约，恢复扫描后由新 Worker 认领 | 重新排队并成功；尝试历史为 `LEASE_EXPIRED` + `succeeded`；处理器仅执行一次，无重复结果；达到上限直接 `failed` | `test_fi_task_faults.py::test_fi01_*` |
| FI-02 | 数据库提交后 Redis 入队失败 | 入队抛 `ConnectionError`；`WorkerRuntime` 经数据库轮询认领 | 任务保持 `queued` 不丢失；Worker 扫描后完成并置 `succeeded` | `test_fi_task_faults.py::test_fi02_*` |
| FI-03 | 同一任务重复投递 / ACK 失败 | 同一 `task_id` 发布两次；ACK 抛错保留消息后重投 | 业务处理器仅执行一次、尝试历史 1 条；重复消息被安全 ACK | `test_fi_task_faults.py::test_fi03_*` |
| FI-04 | 连续注入可重试错误至上限 / 死信 | 处理器持续抛错 / 抛 `TaskPermanentError` / 未注册任务类型 | 3 次尝试后 `failed`，退避 5s、10s，尝试历史与错误信息完整；永久错误 1 次即失败 | `test_fi_task_faults.py::test_fi04_*` |
| FI-05 | 越权访问与路径 ID 篡改（EV-03） | 买家/其他传承人访问他人作品、匹配、定价与图片 | 全部被拒（`40301`/`40303`/`40401`）；公开列表不泄露草稿；身份字段篡改被 400 拒绝 | `test_fi_security_faults.py::test_fi05_*` |
| FI-06 | JWT 刷新并发/重放、登出、禁用账号 | 旧 Refresh Token 重放；登出后访问；禁用后访问/刷新；令牌过期 | 家族撤销、新旧 Access 立即失效 `40102`、重放 `40102`、登出 `40102`、禁用 `40103`、过期 `40101` | `test_fi_security_faults.py::test_fi06_*` |
| FI-07 | 大模型超时、Embedding 失败、WebSocket 断开 | 主模型 503 / 全部超时；Embedding 抛错；事件窗口裁剪后断线重连 | 自动切备用模型（`used_fallback=true`）；全部失败抛 `LLMGatewayError` 不编造内容；关键词降级 `degraded=true`；断线缺口由快照补偿 | `test_fi_degradation_faults.py::test_fi07_*` |
| FI-08 | 市场真实性（空/少量/陈旧/正常样本） | 空样本、3 条样本、超期样本、6 条正常样本 | 空样本无结论；少量样本仅展示区间且 `demand_level=null`；陈旧样本被时间窗过滤；正常样本含 `data_deadline`、`sources` 与免责声明 | `test_fi_degradation_faults.py::test_fi08_*` |
| FI-09 | 数据库/Redis 不可用（依赖降级） | 不配置数据库 + 无效 Redis 地址启动应用 | `/health/live` 200；`/health/ready` 503 `database=not_configured`；业务接口 `50301`；进程不崩溃 | `test_fi_degradation_faults.py::test_fi09_*` |

## 执行结果（2026-12-24，Day 10）

- 环境：Windows 11 + Python 3.13 临时虚拟环境（安装 `backend[dev]`），无 Docker 守护进程、无本地 PostgreSQL/Redis。
- 命令：`pytest tests/fault_injection` → **27 passed**（任务类 9、安全类 6、降级/真实性/依赖类 12）。
- 同环境既有回归：`pytest tests/api` 179 passed（含本次新增 50 条），`pytest backend/tests` 157 passed。

## 边界与真实 Docker 环境执行说明

以下为如实标注的覆盖边界，不把进程内模拟写成真实环境执行：

1. **Worker 进程终止（FI-01）**：本套件模拟「认领后进程失联、租约过期」，未真正 `docker compose stop worker`。真实环境补充步骤：
   ```bash
   # 启动开发栈并迁移（需 Docker Desktop 可用）
   bash deploy/scripts/dev-up.sh
   # 构造长耗时任务或直接使用测试任务类型，观察 async_tasks / async_task_attempts：
   docker compose -f docker-compose.dev.yml stop worker
   docker compose -f docker-compose.dev.yml start worker
   docker compose -f docker-compose.dev.yml logs worker | grep -E "recover|lease|task"
   ```
2. **Redis 入队失败 / 重复投递（FI-02、FI-03）**：本套件通过 `InjectionQueue` 注入发布/ACK 异常；真实环境可短暂停止 Redis 容器或 `redis-cli XADD` 重复投递同一 `task_id`，核对 `async_tasks`、`async_task_attempts` 与业务结果表无重复。
3. **故障注入范围**：FI-05/FI-06/FI-08 已在接口层与故障套件中验证；`/ws/agent/{session_id}` 真实网络断连重连、浏览器轮询补偿由成员C 的 UI 自动化与前端断线逻辑覆盖，本套件验证后端事件重放与快照接口。
4. **JWT 家族撤销已修复**：Refresh 重放触发家族撤销后，`authenticate` 会校验 Access Token 绑定会话是否仍活跃（`auth_sessions.revoked_at IS NULL`），新旧 Access Token 均立即返回 `40102`；`test_fi06_refresh_reuse_revokes_whole_family` 已按新语义断言。登出幂等接口通过 `allow_revoked=True` 保留重复调用能力。
5. **真实环境补齐待办**：Docker 可用后按上面命令补录 `async_tasks`/尝试表查询输出、Worker 日志与恢复耗时，并在测试报告标注实际执行日期与执行人。

## 真实 Docker 环境执行（2026-12-26 已执行）

本机 Docker Desktop 可用后，已用隔离 Compose 项目执行真实组件故障注入（真实 PostgreSQL 16+pgvector、真实 Redis、真实 backend/worker 镜像容器），脚本与记录：

- 编排与执行器：`tests/fault_injection/real_docker/`（`docker-compose.p4-16.yml`、`fi_worker.py`、`run_p4_16.py`）
- 执行命令（仓库根目录）：`backend/.venv/Scripts/python.exe tests/fault_injection/real_docker/run_p4_16.py`
- 执行记录：`docs/testing/P4-16-真实Docker故障注入记录-2026-12-26.md`
- 证据（数据库快照、日志摘录、结果 JSON）：`docs/testing/evidence/P4-16-2026-12-26/`

覆盖场景：FI-01 Worker 强制终止与 60s 租约到期恢复（attempt1 `LEASE_EXPIRED` → attempt2 succeeded）、FI-03 Redis Streams 重复投递只执行一次与安全 ACK、FI-04 可重试错误退避至上限死信与永久错误不重试、FI-02 Redis 停写（`NOREPLICAS`）与完全不可用（入库 queued、Worker 保持 running、经 PostgreSQL 轮询补投成功、Redis 恢复后继续消费）、FI-09 数据库不可用（`/health/live` 200、`/health/ready` 503、进程不崩溃、恢复后继续处理任务）、WebSocket 票据连接/断线后 `after_sequence` 补发与旧票据 4401 拒绝。

执行中发现并修复真实缺陷：WebSocket 路由 `get_ws_hub(request: Request)` 在真实 uvicorn WebSocket 作用域无法注入（握手 500），改为 `HTTPConnection` 并补不覆盖依赖的回归测试。
