# backend

遗脉后端（FastAPI + SQLAlchemy 2.0 + Pydantic v2）最小可运行骨架。

## 当前文件

- `app/main.py`：FastAPI 应用入口与 `/health/live` 存活检查
- `tests/test_health.py`：存活检查测试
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

安装依赖并启动：

```bash
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

验证存活检查：

```bash
curl http://localhost:8000/health/live
pytest
```

## 规范

遵循仓库根目录的 `AGENTS.md` 与 `CONTRIBUTING.md`；配置从环境变量读取，不在代码或仓库中保存真实密钥。
