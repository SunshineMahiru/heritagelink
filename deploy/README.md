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
| `worker` | 独立 Worker 占位，入口 `python -m app.worker.runner`，归属 `reserved` profile，待镜像构建后启用 | — |
| `model-inference` | 模型推理服务占位，归属 `reserved` profile，待 P2-22 服务与镜像可用后启用 | — |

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

## 镜像构建（P4-09，进行中）

构建上下文为仓库根目录，Dockerfile 位于 `deploy/docker/`：

| 镜像 | Dockerfile | 说明 | 状态 |
| --- | --- | --- | --- |
| `heritagelink-backend:dev` | `deploy/docker/backend.Dockerfile` | Python 3.12-slim，非 root 用户运行 `python -m uvicorn app.main:app`（8000），不自动执行迁移 | 已构建并通过容器 `/health/live` 冒烟（2026-12-21）；未配置数据库时 `/health/ready` 按预期返回 503 |
| `heritagelink-frontend:dev` | `deploy/docker/frontend.Dockerfile` | Node 22 多阶段构建，Nginx 1.27 提供 SPA 静态资源（80） | 已构建并通过容器 `/healthz`、首页与 SPA 回退冒烟（2026-12-21） |
| `heritagelink-worker:dev` | `deploy/docker/worker.Dockerfile` | Python 3.12-slim，非 root 用户运行 `python -m app.worker.runner`，不暴露端口 | 已构建并通过容器导入、非 root 用户与 Redis 消费组冒烟（2026-12-22，构建时使用阿里云 PyPI 镜像） |
| `heritagelink-model-inference:dev` | 待补 | 内部端口 8100，依赖 P2-22 `model/inference/` 推理服务与只读权重挂载 | 待前置任务完成 |

构建命令（仓库根目录执行；网络受限时可用 `--build-arg` 覆盖包源，默认使用官方 PyPI 与 npm registry）：

```bash
docker build -f deploy/docker/backend.Dockerfile -t heritagelink-backend:dev --build-arg PIP_INDEX_URL=https://pypi.org/simple .
docker build -f deploy/docker/worker.Dockerfile -t heritagelink-worker:dev --build-arg PIP_INDEX_URL=https://pypi.org/simple .
docker build -f deploy/docker/frontend.Dockerfile -t heritagelink-frontend:dev --build-arg NPM_REGISTRY=https://registry.npmjs.org/ .
```

后端镜像启动示例（环境变量按 `.env.example` 通过环境变量或 `--env-file` 注入，镜像内不保存凭据）：

```bash
docker run --rm -p 127.0.0.1:8000:8000 --env-file .env heritagelink-backend:dev
```

> 2026-12-21 本地已使用可达镜像源拉取基础镜像并完成后端、前端镜像构建与容器冒烟；2026-12-22 补充 Worker Dockerfile 并成功构建 `heritagelink-worker:dev`（328MB），验证非 root 用户、模块导入与 Redis 消费组创建。模型推理 Dockerfile 待 P2-22 `model/inference/` 骨架落地后补齐。

## 生产/单机部署编排（P4-10，预研）

根目录 `docker-compose.yml` 提供单机 ECS/演示环境的完整组件编排（Nginx、FastAPI、独立 Worker、PostgreSQL 16 + PgVector、Redis 7、MinIO、MinIO 初始化、Prometheus、Grafana、Alertmanager、Node/PostgreSQL/Redis Exporter）。

- 复制 `.env.example` 为 `.env`，替换 `POSTGRES_PASSWORD`、`MINIO_ROOT_PASSWORD`、`REDIS_PASSWORD`、`GRAFANA_ADMIN_PASSWORD` 等口令；生产 `APP_BASE_URL` 与 `CORS_ORIGINS` 必须为 HTTPS。
- 将 RS256 JWT 密钥文件放到 `deploy/secrets/jwt_private.pem`、`deploy/secrets/jwt_public.pem`，或通过 `JWT_PRIVATE_KEY_FILE` / `JWT_PUBLIC_KEY_FILE` 指定；`deploy/secrets/` 不提交真实密钥。
- `migrate` 一次性服务在启动时执行 `alembic upgrade head`；`minio-init` 幂等创建并保持三个私有 Bucket。
- Prometheus 抓取后端 `/metrics` 与 Exporter；Grafana 仅绑定 `127.0.0.1:3001`，Prometheus 仅绑定 `127.0.0.1:9090`，Alertmanager 仅内网使用。
- 模型推理服务 `model-inference` 归入 `model` profile，待 P2-22 服务与镜像就绪后启用；当前不提供可构建的模型推理 Dockerfile。
- 启动命令（仓库根目录）：

```bash
docker compose -f docker-compose.yml config -q
docker compose -f docker-compose.yml up -d --build
```

- 首次启动前检查：JWT 密钥文件存在且权限受控、`.env` 已替换默认口令、`docker compose -f docker-compose.yml --profile model config -q` 通过。
- 验证状态：`docker compose -f docker-compose.yml config -q` 与 `--profile model` 静态校验通过；后端/前端/Worker 镜像已本地构建。尚未执行生产编排 `docker compose up`、Grafana 仪表盘/Alertmanager 实际告警与云上部署，需在 P4-13/P4-14 补做冒烟与记录。

## CI

- `.github/workflows/ci.yml`：GitHub Actions，在 `main`、`dev`、`feature/*`、`fix/*`、`docs/*` 推送与面向 `main`/`dev` 的 PR 上执行后端 lint（Ruff、Black、isort）与 pytest、前端 ESLint 与 Vitest 单测、类型检查与构建，以及 `deploy/scripts/` 的 bash 语法检查（`bash -n`）。
- `.workflow/branch-pipeline.yml`：Gitee Go 分支流水线，执行相同检查。

前端 ESLint 与 Vitest 已在 `frontend/package.json` 配置并由 CI 自动执行；后端 lint 使用 `backend/pyproject.toml` 现有配置；前端 `format:check` 由开发者在本地运行（命令见 `frontend/README.md`）。
