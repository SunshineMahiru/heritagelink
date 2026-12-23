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
| `test_publish.py`（待建） | 文案生成、草稿与确认发布 | AC-07 | — |
| `test_intents.py`（待建） | 意向提交与处理 | AC-08 | — |
| `test_consistency.py`（待建） | 跨模块状态一致性 | AC-09 | — |

`test_*.py` 随对应后端模块合入 `dev` 后滚动补齐（Day 7 起滚动执行，Day 10-11 回归）。截至 2026-12-23：`dev` 已合入健康检查、认证、作品、市场、知识库路由；作品分析任务（接口规范 3.10~3.12）、文案发布（第 7 节）、意向（6.3~6.9）尚无后端实现，对应文件保持待建，不预写假接口断言。

## 运行

在仓库根目录执行：

```bash
pytest tests/api
```

需要 `backend` 的 dev 依赖（`pytest`、`httpx` 等，见 `backend/pyproject.toml`）。`tests/api/pytest.ini` 已把 `backend` 加入 `pythonpath`，无需额外配置。

## 最近执行结果

- 2026-12-23（Day 9，Python 3.13 临时虚拟环境，安装 `backend[dev]`）：`pytest tests/api` → **129 passed**（health 6、auth 39、works 34、market 31、knowledge 19）；`pytest backend/tests` → 119 passed。
- 同一提交通过 `ruff check`、`black --check`、`isort --check-only`（使用 `backend/pyproject.toml` 配置）。

## 权限异常场景说明

- 未认证：不带 Token 访问受保护接口，期望 HTTP 401 与 `40101`。
- 越权：使用用户 A 的 Token 访问用户 B 的资源，期望 HTTP 403 与 `40303`（或按接口规范以 404 防止枚举）。
- 角色不足：买家访问传承人专属操作，期望 HTTP 403 与 `40301`。
- 账号被禁用：期望 HTTP 401 与 `40103`。
- 对象不存在或不可见：期望 HTTP 404 与 `40401`。
- 未配置数据库（`database_url=None`）：业务接口返回 HTTP 503 与 `50301`。

## 已知环境差异（2026-12-23 记录）

- 后端 `app/api/works.py` 的 `get_optional_principal` 在携带 `Authorization` 时直接调用 `get_auth_service(request)`，不经过 FastAPI 依赖注入；在无数据库的测试环境里，公开详情接口带 Token 访问会绕过 `get_auth_service` 的测试覆盖而返回 `50301`。`api_support.py` 用同一认证 Service 覆盖 `get_optional_principal` 以复现其行为，未修改后端源码；是否把该函数改为 `Depends(get_auth_service)` 由后端负责人决定。
