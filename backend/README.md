# backend

遗脉后端（FastAPI + SQLAlchemy 2.0 + Pydantic v2）最小可运行骨架。

## 当前文件

- `app/main.py`：应用工厂 `create_app`、CORS 中间件与应用入口
- `app/core/config.py`：类型化环境配置与启动期校验（配置单例 `get_settings`）
- `app/api/health.py`：`/health/live` 存活检查、`/health/ready` 就绪检查
- `app/db/base.py`：SQLAlchemy 声明式基类
- `app/db/session.py`：异步引擎、会话工厂与连接探测
- `alembic/` 与 `alembic.ini`：Alembic 迁移骨架（连接串读取 `DATABASE_URL`，首个业务迁移见任务 P3-01）
- `tests/`：健康检查、配置校验与数据库连接管理测试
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

## 数据库迁移骨架

```bash
# 需先配置 DATABASE_URL；首个业务迁移按《数据库设计》第 8.1 节在 P3-01 编写
alembic current
alembic history
```

## 规范

遵循仓库根目录的 `AGENTS.md` 与 `CONTRIBUTING.md`；配置从环境变量读取，不在代码或仓库中保存真实密钥。
