# backend

遗脉后端（FastAPI + SQLAlchemy 2.0 + Pydantic v2）最小可运行骨架。

## 当前文件

- `app/main.py`：应用工厂 `create_app`、CORS 中间件与应用入口
- `app/core/config.py`：类型化环境配置与启动期校验（配置单例 `get_settings`）
- `app/api/health.py`：`/health/live` 存活检查、`/health/ready` 就绪检查
- `app/db/base.py`：SQLAlchemy 声明式基类
- `app/db/session.py`：异步引擎、会话工厂与连接探测
- `app/agent/prompt_registry.py`：提示词版本注册表与内容哈希校验（P3-07）
- `app/agent/prompts/<agent_type>/<version>.md`：已登记的系统提示词文本（`analysis`、`market_match`、`copywriting`、`chat`）
- `alembic/` 与 `alembic.ini`：Alembic 迁移配置与初始迁移 `versions/0001_initial_schema.py`（P3-01，连接串读取 `DATABASE_URL`）
- `tests/`：健康检查、配置校验、数据库连接管理与提示词注册表测试
- `pyproject.toml`：依赖声明与 Ruff、Black、isort、pytest 配置

后续业务模块与数据库迁移按实现进度逐步加入。

## 本地运行

> 当前仓库不包含 `backend/.venv`（虚拟环境不提交 Git）；系统默认 Python 可能未安装本项目依赖。首次运行时请先按下面步骤创建并激活 `backend/.venv`，在其中安装依赖后再运行测试与服务，不要直接依赖系统解释器。

```bash
cd backend
python -m venv .venv
```

按系统激活虚拟环境：

```bash
# Windows Git Bash
source .venv/Scripts/activate
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate
```

安装依赖并配置环境变量：

```bash
pip install -e ".[dev]"
# 在仓库根目录复制示例配置，按需修改本机数据库连接
cp ../.env.example ../.env
```

启动服务并验证：

```bash
uvicorn app.main:app --reload --port 8000
curl http://localhost:8000/health/live   # {"status":"ok"}
curl -i http://localhost:8000/health/ready
```

`/health/ready` 在未配置或无法连接数据库时返回 503，并给出 `checks.database`（`not_configured` 或 `unreachable`）；数据库可执行 `SELECT 1` 时返回 200。

## 测试与代码检查

```bash
pytest -q
ruff check .
black --check .
isort --check-only .
```

## 环境变量

配置从环境变量或仓库根目录 `.env`（`backend/.env` 优先级更高）读取，字段名不区分大小写：

| 变量 | 开发/测试默认值 | 说明 |
|------|-----------------|------|
| `APP_ENV` | `development` | `development` / `test` / `production` |
| `APP_BASE_URL` | `http://localhost:8000` | 公网基准地址，生产环境必须为 HTTPS |
| `CORS_ORIGINS` | `http://localhost:5173` | 逗号分隔的白名单，禁止 `*`，生产环境必须为 HTTPS |
| `APP_TIMEZONE` | `Asia/Shanghai` | 看板自然日聚合时区 |
| `DATABASE_URL` | 空 | PostgreSQL 连接串（`postgresql+psycopg://...`）；生产环境必填 |
| `DATABASE_ECHO` | `false` | 是否输出 SQL 日志，仅用于本地调试 |

## 数据库迁移

```bash
# 需先配置 DATABASE_URL（PostgreSQL 16 + pgvector 扩展）
alembic upgrade head          # 执行初始迁移 0001_initial_schema
alembic downgrade base        # 仅用于空库/测试库；会删除全部表，执行前先备份
alembic current
alembic history
```

- `0001_initial_schema` 依据《数据库设计》第 2 章 DDL 与 8.1 节迁移规则组装：`CREATE EXTENSION IF NOT EXISTS vector` → `set_updated_at()` 等触发器函数 → 工艺字典表与初始数据 → 37 张业务表（按外键依赖顺序）→ 索引/触发器/约束；不创建 IVFFlat 索引。
- 当前为**草案**：尚未对真实数据库执行过 `upgrade head`（本机 Docker 守护进程未启动），需在数据库可用后按《数据库设计》8.2 节启动验收清单核对；验收后再走评审合并。
- 修改表结构必须新增迁移版本，禁止修改已执行迁移；直接改 `0001_initial_schema.py` 仅限尚未合并评审的草案阶段。

## 提示词版本注册表

提示词模板按 `agent_type` 与版本号存放于 `app/agent/prompts/<agent_type>/<prompt_version>.md`，由 `app/agent/prompt_registry.py` 登记元数据并校验内容哈希：

- 当前注册版本为 `v0.2`；`status` 表示已完成的最强验证层级（当前为静态走查通过，运行证据待真实联调后补录）。
- 内容哈希为规范化 UTF-8 文本（LF 行尾、去除末尾空行后保留单个换行）的 SHA-256。加载时文件内容与登记哈希不一致会直接报错。
- 修改提示词内容必须新增版本（如 `v0.3`）：新建 `prompts/<agent_type>/v0.3.md`，在注册表中登记新版本、哈希、创建时间与变更原因，并更新测试中的哈希清单；禁止原地修改已登记版本。
- 会话 State 通过 `PromptVersion.state_fields()` 记录 `prompt_version`，结构化日志通过 `log_fields()` 记录类型、版本与哈希，不输出提示词正文。

## 规范

遵循仓库根目录的 `AGENTS.md` 与 `CONTRIBUTING.md`；配置从环境变量读取，不在代码或仓库中保存真实密钥。
