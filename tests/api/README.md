# tests/api — 接口自动化测试

对应任务 **P4-03 接口自动化测试**（测试计划 4.3 节）。脚本放在公开仓 `tests/api/`，不包含真实凭据。

## 约定

- 工具：pytest + FastAPI `TestClient`；不连接真实数据库、Redis、对象存储，降级依赖用夹具替换。
- 三类场景：每个模块至少覆盖正常、参数异常、权限异常；用例命名 `test_<场景>_<预期>`。
- 断言依据：HTTP 状态码、`code`、`errors[].field/code`、关键业务字段与数据库副作用（接口规范 1.4 / 1.5）。
- 测试素材：上传类用图由 `feature/test-fixtures` 分支提供（合入后位于 `tests/fixtures/`，脚本生成、二进制不入库）。
- 公共夹具：`api_support.py` 提供 `ApiEnv`（认证复用 `backend/tests` 的内存 Store 与可推进时钟，作品 / 市场 / 知识库使用内存 Store 覆盖路由依赖）与测试账号注册辅助函数；每个用例新建环境、互不共享状态。测试账号经真实「发送验证码 → 注册」接口取得 Access Token，不在夹具里伪造登录态。

## 模块划分

| 文件 | 覆盖范围 | 对应验收项 | 当前用例数 |
| --- | --- | --- | --- |
| `test_health.py` | 健康检查、方法限制、CORS 来源校验 | P3-01 基线 | 6 |
| `test_auth.py` | 验证码、注册、登录、当前用户、刷新旋转与重放检测、单会话/全部登出、限流 `42901` + `Retry-After`、CSRF 来源、JSON 格式错误、未配置数据库 `50301` | AC-01 | 39 |
| `test_works.py` | 作品创建（幂等键重放/载荷冲突 `40901`）、我的作品与公开列表、详情与可见性、更新版本冲突 `40903`、删除与下架、图片归属/用途/绑定/过期校验、参数与角色/所有者校验 | AC-02、AC-03（作品部分） | 34 |
| `test_market.py` | 市场趋势（样本统计、样本不足与空样本限制）、匹配买家列表与所有权、定价建议 `pricing-v1`、确认定价与幂等键、参数与角色校验 | AC-06 | 31 |
| `test_knowledge.py` | 知识检索（关键词降级 `degraded=true`、子类过滤、空结果）、文档详情、参数校验（`top_k`、工艺-子类一致性）、认证校验 | AC-05 | 19 |
| `test_publish.py` | 文案生成会话、草稿创建/查询/编辑/拒绝/版本冲突、站内与外部手工确认发布及幂等重放、发布记录；角色/所有者/未配置数据库 `50301` | AC-07 | 18 |
| `test_intents.py` | 从作品/匹配提交意向、幂等重放与载荷冲突、重复意向 `40902`、列表/详情/回复/状态流转、通知列表筛选与已读、参与者与角色隔离 | AC-08 | 11 |
| `test_agent.py` | 智能体会话创建/列表/详情、消息幂等、历史与工具记录分页、人工确认（approve/modify/reject）、中断与带幂等键恢复；分析任务受理/查询与结果查询 | AC-03、AC-05 | 12 |
| `test_files.py` | 短期签名文件读取、签名篡改/过期/缺参 `40102`/`40001`、非法桶与路径穿越 `40401`、私有缓存与 `nosniff` 响应头 | 接口规范 11.2 | 5 |
| `test_ws_tickets.py` | WebSocket 一次性票据（会话/任务通道）签发、路径格式、参数校验、非所有者/已完成/不存在错误码 | 接口规范第 12 节 | 4 |

`test_*.py` 随对应后端模块合入 `dev` 后滚动补齐（Day 7 起滚动执行，Day 10-11 回归）。截至 2026-12-24：`dev` 已合入健康检查、认证、作品、市场、知识库、发布、意向/通知、智能体与分析任务、签名文件与 WebSocket 票据路由；新增用例通过 `flow_support.py` 装配发布、意向/通知内存 Store 与智能体/分析服务记录替身，不连接真实数据库、Redis 与对象存储。

说明：`test_consistency.py` 类跨模块状态一致性由服务层既有测试与故障注入套件（`tests/fault_injection/`）共同覆盖，本目录不重复预写跨 Store 假数据；`test_agent.py` 的会话/任务服务使用路由层记录替身，用于验证鉴权、幂等键、参数校验与响应包装，字段级状态机与权限规则由 `backend/tests/test_agent_*.py`、`test_intentions*.py`、`test_publish.py` 覆盖。

## 运行

在仓库根目录执行：

```bash
pytest tests/api
```

需要 `backend` 的 dev 依赖（`pytest`、`httpx` 等，见 `backend/pyproject.toml`）。`tests/api/pytest.ini` 已把 `backend` 加入 `pythonpath`，无需额外配置。

## 最近执行结果

- 2026-12-23（Day 9，Python 3.13 临时虚拟环境，安装 `backend[dev]`）：`pytest tests/api` → **129 passed**（health 6、auth 39、works 34、market 31、knowledge 19）；`pytest backend/tests` → 119 passed。
- 2026-12-24（Day 10，同一验证环境）：`pytest tests/api` → **179 passed**（health 6、auth 39、works 34、market 31、knowledge 19、publish 18、intents 11、agent 12、files 5、ws_tickets 4）；新增 50 条用例通过 `ruff check`、`black --check`、`isort --check-only --settings-path backend/pyproject.toml`。

## 权限异常场景说明

- 未认证：不带 Token 访问受保护接口，期望 HTTP 401 与 `40101`。
- 越权：使用用户 A 的 Token 访问用户 B 的资源，期望 HTTP 403 与 `40303`（或按接口规范以 404 防止枚举）。
- 角色不足：买家访问传承人专属操作，期望 HTTP 403 与 `40301`。
- 账号被禁用：期望 HTTP 401 与 `40103`。
- 对象不存在或不可见：期望 HTTP 404 与 `40401`。
- 未配置数据库（`database_url=None`）：业务接口返回 HTTP 503 与 `50301`。

## 已知事项（2026-12-23 更新）

- 后端 `app/api/works.py` 的 `get_optional_principal` 已改为通过 `Depends(get_auth_service)` 获取认证 Service，公开详情接口带 Token 访问可在测试环境正确复用认证依赖覆盖；`api_support.py` 中对应的临时覆盖已移除。
