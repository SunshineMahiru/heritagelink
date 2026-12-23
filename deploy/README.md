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

- `.github/workflows/ci.yml`：GitHub Actions，在 `main`、`dev`、`feature/*`、`fix/*`、`docs/*` 推送与面向 `main`/`dev` 的 PR 上执行后端 lint（Ruff、Black、isort）与 pytest、`tests/api` 接口自动化测试、前端 ESLint 与 Vitest 单测、类型检查与构建，以及 `deploy/scripts/` 全部脚本的 bash 语法检查（`bash -n`）。
- `.workflow/branch-pipeline.yml`：Gitee Go 分支流水线，执行相同检查（含 `tests/api` 与部署脚本语法检查）。

前端 ESLint 与 Vitest 已在 `frontend/package.json` 配置并由 CI 自动执行；后端 lint 使用 `backend/pyproject.toml` 现有配置；前端 `format:check` 由开发者在本地运行（命令见 `frontend/README.md`）。

## CI/CD 镜像发布与部署（P4-11，待评审）

在基础 CI 之上补充镜像构建、扫描、SBOM、条件推送与审批后部署骨架。本部分复用 P4-09 的 `deploy/docker/*.Dockerfile` 与 P4-10 的 `docker-compose.yml`，在评审合入前作为独立分支提交。

### 1. 镜像发布流水线（`.github/workflows/release-images.yml`）

- **触发**：推送到 `main`，或手动 `workflow_dispatch`。
- **构建**：使用构建上下文为仓库根目录的 `deploy/docker/` Dockerfile，矩阵构建 `heritagelink-backend`、`heritagelink-worker`、`heritagelink-frontend` 三个镜像，标签为 `sha-<12 位提交前缀>`；可通过仓库变量 `PIP_INDEX_URL`、`NPM_REGISTRY` 覆盖 Python、npm 镜像源。模型推理镜像 `model-inference` 待 P2-22 推理服务与权重就绪后补充，本次不构建。
- **扫描**：Trivy 扫描镜像内操作系统与依赖库漏洞（`severity=CRITICAL`、`ignore-unfixed=true`），发现未修复的严重漏洞时该镜像任务失败、不进入后续推送；扫描结果以 SARIF 上传为 Actions 产物。
- **SBOM**：生成 SPDX JSON SBOM，作为 Actions 产物保存（`sbom-<service>-<sha>`）。
- **条件推送**：仅在以下条件全部满足时登录 `ghcr.io` 并推送 `ghcr.io/<owner>/heritagelink-<service>:sha-<12 位提交前缀>`：事件为 `push`、分支为 `main`、仓库变量 `GHCR_PUSH_ENABLED` 不为 `false`、登录成功。推送后记录 `ghcr.io/...@sha256:...` 形式的 digest。缺少权限、非 `main` 推送或推送失败时给出提示并降级为只构建、扫描与 SBOM，不阻断工作流；推送失败不会产出 digest 条目。
- **发布清单**：所有镜像任务成功后，汇总推送得到的 digest 生成 `image-digests-<完整提交 sha>` 产物（纯文本，每行一个 `repo@sha256:...`），供审批部署填写镜像引用；未推送时记录说明。
- **GitHub 仓库设置**：`Packages` 权限使用工作流的 `packages: write` 与内置 `GITHUB_TOKEN`（首次推送可能需要仓库 Actions 的 Workflow permissions 允许写包）；可在仓库 Variables 设置 `GHCR_PUSH_ENABLED=false` 临时关闭推送。

### 2. 部署流水线（`.github/workflows/deploy.yml`）

- **触发**：仅手动 `workflow_dispatch`，参数为 `action`（`deploy` / `rollback`，默认 `deploy`）、`version`（镜像标签或版本标识，`deploy` 时必填）、`backend_image` / `worker_image` / `frontend_image`（可填发布清单中的 digest 引用，留空时使用 `ghcr.io/<owner>/heritagelink-<service>:<version>`）、`dry_run`（默认 `true`）。
- **校验任务**：执行 `bash -n deploy/scripts/*.sh`，并用占位环境变量校验生产 compose 与 `--profile model` 配置。
- **审批**：`deploy` 任务绑定 `production` Environment。需在仓库 Settings → Environments 中为 `production` 配置 Required reviewers，关闭 `dry_run` 时才会真正连接服务器。
- **默认 dry-run**：`dry_run=true` 时只输出部署计划摘要，不读取服务器凭据、不建立 SSH 连接。
- **实际执行前置条件**（关闭 `dry_run` 时）：
  - 仓库 Secrets：`ECS_HOST`、`ECS_USER`、`ECS_SSH_KEY`、`ECS_APP_DIR`（主机上仓库检出目录的绝对路径）；
  - ECS 主机仓库目录内已有 `.env`（按 `.env.example` 替换全部口令/密钥）、`deploy/secrets/jwt_private.pem` 与 `jwt_public.pem`、本分支部署脚本，且工作区无未提交改动；
  - 主机已按需执行 `docker login ghcr.io`（私有镜像需只读包凭据），可拉取目标镜像。
- **执行动作**：通过 SSH 在 `ECS_APP_DIR` 运行 `deploy/scripts/deploy.sh`（`deploy`）或 `deploy/scripts/rollback.sh`（`rollback`）。`deploy` 传入 `version` 与三个完整镜像引用；`rollback` 使用主机 `deploy/releases/previous.env` 记录的上一版本。

### 3. 主机部署与回滚脚本（`deploy/scripts/`）

| 脚本 | 用途 | 说明 |
| --- | --- | --- |
| `lib.sh` | 公共函数 | 路径约定、镜像引用与版本校验、`deploy/releases/*.env` 读写（仅允许 `VERSION`、`BACKEND_IMAGE`、`WORKER_IMAGE`、`FRONTEND_IMAGE` 四个键） |
| `deploy.sh` | 单机发布 | `bash deploy/scripts/deploy.sh --version <版本> --backend-image <ref> --worker-image <ref> --frontend-image <ref>`；先执行数据库备份，再写入 `deploy/releases/current.env`（上一版本保留为 `previous.env`），拉取目标镜像并 `docker compose up -d --no-build --wait`（含 `migrate` 服务 expand 迁移），随后运行冒烟；启动/健康检查或冒烟失败时自动切回 `previous.env` 并复检，仍失败则提示人工介入 |
| `rollback.sh` | 手动回滚 | `bash deploy/scripts/rollback.sh`；读取 `previous.env` 拉取并启动上一版本，冒烟通过后将 `current.env` 置回上一版本，原 `current.env` 另存 `failed.env` |
| `backup.sh` | 预部署备份 | `bash deploy/scripts/backup.sh`；通过 `docker compose exec -T postgres pg_dump -Fc` 导出到 `deploy/backups/heritagelink-postgres-<UTC>.dump`，生成同名 `.sha256` 校验文件 |
| `smoke.sh` | 冒烟检查 | `bash deploy/scripts/smoke.sh`；校验 Nginx `/healthz` 返回 `ok`、backend 容器内 `/health/live`、`/health/ready`、`/metrics` 均为 200 且 ready 状态为 `ok`，并确认 `nginx`、`backend`、`worker`、`postgres`、`redis`、`minio` 均在运行；`SMOKE_BASE_URL` 可覆盖入口地址 |

- 运行产物 `deploy/releases/`、`deploy/backups/`、`deploy/secrets/` 与 `.env` 已被 `.gitignore` 忽略，不进入版本库。
- 回滚只切换应用镜像到上一版本并复检；涉及不兼容数据变更时按备份恢复预案人工处理，不自动执行 `alembic downgrade`。

### 4. 验证状态与限制（2026-12-23）

- **已做静态验证**：`bash -n deploy/scripts/*.sh` 通过；`docker compose -f docker-compose.yml config -q`、`--profile model config -q` 与开发编排 `--profile reserved config -q` 通过；监控 YAML 解析通过；`lib.sh` 发布文件读写与非法引用/未知键拒绝通过本地构造测试；GitHub Actions 两个新工作流 YAML 可解析。
- **未执行 / 未验证**：未在 GitHub Actions 上实际运行 `release-images.yml` 与 `deploy.yml`（未推送到 GitHub 镜像、未触发工作流）；未实际构建镜像或推送 GHCR（本地 Docker 守护进程不可用、未配置 registry 凭据）；未执行生产 `docker compose up`；未在 ECS 上运行 `deploy.sh`、`rollback.sh`、`backup.sh`、`smoke.sh` 或 SSH 部署；Grafana/Alertmanager 告警、域名 HTTPS 与真实冒烟留待 P4-13/P4-14 实机验证。
- **后续**：接入 ECS 后配置 Secrets 与 `production` 审批人，在主机完成首次 `docker compose up` 基线部署后，再验证一次发布与回滚演练；P4-04 UI 自动化与 P4-05 性能脚本尚未纳入本流水线，待联调环境可用后补充。
