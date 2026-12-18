# tests/api — 接口自动化测试

对应任务 **P4-03 接口自动化测试**（测试计划 4.3 节）。脚本放在公开仓 `tests/api/`，不包含真实凭据。

## 约定

- 工具：pytest + FastAPI `TestClient`；不连接真实数据库、Redis、对象存储，降级依赖用夹具替换。
- 三类场景：每个模块至少覆盖正常、参数异常、权限异常；用例命名 `test_<场景>_<预期>`。
- 断言依据：HTTP 状态码、`code`、`errors[].field/code`、关键业务字段与数据库副作用（接口规范 1.4 / 1.5）。
- 测试素材：上传类用图由 `feature/test-fixtures` 分支提供（合入后位于 `tests/fixtures/`，脚本生成、二进制不入库）。

## 模块划分

| 文件 | 覆盖范围 | 对应验收项 |
| --- | --- | --- |
| `test_health.py` | 健康检查、方法限制、CORS 来源校验 | P3-01 基线 |
| `test_auth.py`（待建） | 认证：发送验证码、注册、登录、刷新、登出 | AC-01 |
| `test_works.py`（待建） | 作品上传、分析任务创建与查询 | AC-02、AC-03 |
| `test_knowledge.py`（待建） | 知识检索与降级 | AC-05 |
| `test_market.py`（待建） | 市场匹配与定价确认 | AC-06 |
| `test_publish.py`（待建） | 文案生成与发布 | AC-07 |
| `test_intents.py`（待建） | 意向提交与处理 | AC-08 |
| `test_consistency.py`（待建） | 状态一致性与幂等键 | AC-09 |

`test_*.py` 随对应后端模块合入 `dev` 后滚动补齐（Day 7 起滚动执行，Day 10-11 回归）；当前仅落地健康检查基线。

## 运行

在仓库根目录执行：

```bash
pytest tests/api
```

需要 `backend` 的 dev 依赖（`pytest`、`httpx` 等，见 `backend/pyproject.toml`）。`tests/api/pytest.ini` 已把 `backend` 加入 `pythonpath`，无需额外配置。

## 权限异常场景说明

- 未认证：不带 Token 访问受保护接口，期望 HTTP 401 与 `40101`。
- 越权：使用用户 A 的 Token 访问用户 B 的资源，期望 HTTP 403 与 `40303`（或按接口规范以 404 防止枚举）。
- 角色不足：买家访问传承人专属操作，期望 HTTP 403 与 `40301`。
- 账号被禁用：期望 HTTP 401 与 `40103`。
