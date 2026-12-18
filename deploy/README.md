# deploy

用于部署配置与部署脚本。部署相关密钥通过平台 Secret 或环境变量注入，不在仓库中保存真实凭据。

## 开发环境

根目录 `docker-compose.dev.yml` 提供本地开发编排：

| 服务 | 说明 | 本机端口 |
| --- | --- | --- |
| `postgres` | PostgreSQL 16 + PgVector，首次初始化启用 `vector` 扩展 | 5432 |
| `redis` | Redis 7，开启 AOF（`everysec`）与 `noeviction` | 6379 |
| `minio` | MinIO 对象存储，控制台单独认证 | 9000 / 9001 |
| `minio-init` | 一次性任务：幂等创建并保持私有 Bucket `heritage-works`、`heritage-derived`、`heritage-knowledge` | — |
| `backend` | FastAPI Uvicorn 开发服务，挂载 `backend/` 源码 | 8000 |
| `frontend` | Vue 3 Vite 开发服务，挂载 `frontend/` 源码并将 `/api` 代理到后端 | 5173 |
| `worker` / `model-inference` | 独立 Worker 与模型推理服务占位，归属 `reserved` profile，待镜像可用后启用 | — |

所有端口仅绑定 `127.0.0.1`。默认账号口令只用于本机开发，可通过同名环境变量（如 `POSTGRES_PASSWORD`、`MINIO_ROOT_PASSWORD`）覆盖，不得用于生产环境。

### 启动与停止

前置条件：Docker Desktop（Windows/macOS）或 Docker Engine + Docker Compose v2 已启动。

```bash
bash deploy/scripts/dev-up.sh
```

脚本会等待 PostgreSQL、Redis、MinIO、后端与前端健康后执行 MinIO Bucket 初始化，任一步失败返回非零退出码。停止环境：

```bash
bash deploy/scripts/dev-down.sh
```

`dev-down.sh` 保留命名卷数据；如需重置本地数据，请先确认后手动执行 `docker compose -f docker-compose.dev.yml down -v`。

查看包含占位服务的完整配置：

```bash
docker compose -f docker-compose.dev.yml --profile reserved config -q
```

### 健康检查

- PostgreSQL：`pg_isready` 且数据库已安装 `vector` 扩展
- Redis：`redis-cli ping`
- MinIO：`/minio/health/live`
- 后端：`/health/live`
- 前端：开发服务首页可访问

## CI

- `.github/workflows/ci.yml`：GitHub Actions，在 `main`、`dev`、`feature/*`、`fix/*`、`docs/*` 推送与面向 `main`/`dev` 的 PR 上执行后端 lint（Ruff、Black、isort）与 pytest、前端 ESLint 与 Vitest 单测、类型检查与构建，以及 `deploy/scripts/` 的 bash 语法检查（`bash -n`）。
- `.workflow/branch-pipeline.yml`：Gitee Go 分支流水线，执行相同检查。

前端 ESLint 与 Vitest 已在 `frontend/package.json` 配置并由 CI 自动执行；后端 lint 使用 `backend/pyproject.toml` 现有配置；前端 `format:check` 由开发者在本地运行（命令见 `frontend/README.md`）。
