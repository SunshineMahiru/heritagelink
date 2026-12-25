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
| `model-inference` | 模型推理服务，归属 `reserved` profile，镜像由 `deploy/docker/model-inference.Dockerfile` 构建，权重通过 `INFERENCE_WEIGHTS_HOST_DIR` 只读挂载 | — |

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
| `heritagelink-frontend:dev` | `deploy/docker/frontend.Dockerfile` | Node 22 多阶段构建，Nginx（`nginx:stable-alpine`）提供 SPA 静态资源（80） | 已构建并通过容器 `/healthz`、首页与 SPA 回退冒烟（2026-12-21，旧基础镜像；当前 Dockerfile 已改用 `nginx:stable-alpine` 并执行 `apk upgrade`，待重新构建验证） |
| `heritagelink-worker:dev` | `deploy/docker/worker.Dockerfile` | Python 3.12-slim，非 root 用户运行 `python -m app.worker.runner`，不暴露端口 | 已构建并通过容器导入、非 root 用户与 Redis 消费组冒烟（2026-12-22，构建时使用阿里云 PyPI 镜像） |
| `heritagelink-model-inference:dev` | `deploy/docker/model-inference.Dockerfile` | Python 3.12-slim，非 root 用户运行 `python -m model.inference`（内部端口 8100）；不包含权重，需将宿主权重目录只读挂载到 `/models` | 已提供 Dockerfile；权重缺失或校验失败时 `/health/ready` 与 `/infer` 返回 503（未在本机构建，Docker 守护进程不可达） |
| `heritagelink-model-embedding:dev` | `deploy/docker/model-embedding.Dockerfile` | Python 3.12-slim，非 root 用户运行 `python -m model.embedding`（内部端口 8101）；镜像不内置 BGE 权重，首次启动将 `BAAI/bge-base-zh-v1.5` 缓存到命名卷 `/models`（CPU torch 安装） | 已提供 Dockerfile 与 Compose `model-embedding` 服务（profiles: model/reserved），YAML 静态校验通过；本机无 Docker 未实构建 |

构建命令（仓库根目录执行；网络受限时可用 `--build-arg` 覆盖包源，默认使用官方 PyPI 与 npm registry）：

```bash
docker build -f deploy/docker/backend.Dockerfile -t heritagelink-backend:dev --build-arg PIP_INDEX_URL=https://pypi.org/simple .
docker build -f deploy/docker/worker.Dockerfile -t heritagelink-worker:dev --build-arg PIP_INDEX_URL=https://pypi.org/simple .
docker build -f deploy/docker/frontend.Dockerfile -t heritagelink-frontend:dev --build-arg NPM_REGISTRY=https://registry.npmjs.org/ .
docker build -f deploy/docker/model-inference.Dockerfile -t heritagelink-model-inference:dev --build-arg PIP_INDEX_URL=https://pypi.org/simple .
```

后端镜像启动示例（环境变量按 `.env.example` 通过环境变量或 `--env-file` 注入，镜像内不保存凭据）：

```bash
docker run --rm -p 127.0.0.1:8000:8000 --env-file .env heritagelink-backend:dev
```

> 2026-12-21 本地已使用可达镜像源拉取基础镜像并完成后端、前端镜像构建与容器冒烟；2026-12-22 补充 Worker Dockerfile 并成功构建 `heritagelink-worker:dev`（328MB），验证非 root 用户、模块导入与 Redis 消费组创建。模型推理 Dockerfile 已于 2026-12-24 按 P2-22 `model/inference/` 服务补齐；权重不入库，需挂载经 SHA-256 校验的权重目录后才会 `ready`。

## 生产/单机部署编排（P4-10）

根目录 `docker-compose.yml` 提供单机 ECS/演示环境的完整组件编排（Nginx、FastAPI、独立 Worker、PostgreSQL 16 + PgVector、Redis 7、MinIO、MinIO 初始化、Prometheus、Grafana、Alertmanager、Node/PostgreSQL/Redis Exporter）。

- 复制 `.env.example` 为 `.env`，替换 `POSTGRES_PASSWORD`、`MINIO_ROOT_PASSWORD`、`REDIS_PASSWORD`、`GRAFANA_ADMIN_PASSWORD` 等口令；生产 `APP_BASE_URL` 与 `CORS_ORIGINS` 必须为 HTTPS。
- 将 RS256 JWT 密钥文件放到 `deploy/secrets/jwt_private.pem`、`deploy/secrets/jwt_public.pem`，或通过 `JWT_PRIVATE_KEY_FILE` / `JWT_PUBLIC_KEY_FILE` 指定；`deploy/secrets/` 不提交真实密钥。
- `migrate` 一次性服务在启动时执行 `alembic upgrade head`；`minio-init` 幂等创建并保持三个私有 Bucket。
- Prometheus 抓取后端 `/metrics` 与 Exporter；Grafana 仅绑定 `127.0.0.1:3001`，Prometheus 仅绑定 `127.0.0.1:9090`，Alertmanager 仅内网使用。
- 模型推理服务 `model-inference` 归入 `model` profile，镜像由 `deploy/docker/model-inference.Dockerfile` 构建；权重不进入镜像，使用 `INFERENCE_WEIGHTS_HOST_DIR` 指定宿主权重目录并只读挂载到容器 `/models`（默认 `./model/artifacts/weights`）。未挂载有效权重时服务可启动但 `/health/ready` 与 `/infer` 返回 503，不返回伪造预测。
- 知识库 Embedding 服务 `model-embedding` 与 `model-inference` 同属 `model` profile：镜像由 `deploy/docker/model-embedding.Dockerfile` 构建，初始模型缓存写入命名卷 `model_embedding_cache:/models`（`HF_HOME=/models`）；首次启动会下载 `BAAI/bge-base-zh-v1.5`（约 400MB，需网络或预置卷）。后端通过 `EMBEDDING_BASE_URL=http://model-embedding:8101`、`EMBEDDING_API_TOKEN`、`EMBEDDING_DIMENSION=768` 接入；`EMBEDDING_BASE_URL` 留空时知识检索保持关键词降级。P2-11 本地端到端验证（pgserver + 真实 BGE 服务 + 666 切片向量化落库 + 后端 `degraded=false` 检索）见公开仓 `docs/testing/P2-11-Embedding向量检索验证记录-2026-12-25.md`。
- 推理服务环境变量：`INFERENCE_API_TOKEN`（与后端共享，配置后请求须带 `X-Internal-Token`）、`INFERENCE_ALLOWED_HOSTS`（仅允许拉取图片的主机白名单，留空时拒绝所有图片获取；需包含签名 URL 的实际主机：使用 MinIO 时为 `minio`，使用本地存储时为 `APP_BASE_URL` 的主机名）、`INFERENCE_BACKEND`（`auto` 默认按 ONNX → PyTorch → HOG+SVM 尝试，权重缺失时以 `auto` 启动才会按约定进入未就绪态）与 `INFERENCE_DEVICE`；模型镜像不安装 PyTorch 训练依赖，主路径为 ONNX Runtime CPU 或 HOG+SVM 基线。
- 发布脚本限制：`deploy/scripts/deploy.sh`、`rollback.sh` 与 `deploy.yml` 当前只固定/拉取 backend、worker、frontend 三个业务镜像；`model-inference` 由 `release-images.yml` 构建，但未纳入自动发布与回滚固定项，启用 `model` profile 时需通过 `.env` 的 `MODEL_INFERENCE_IMAGE` 指定镜像，待真实权重就绪后再纳入发布记录。
- 启动命令（仓库根目录）：

```bash
docker compose -f docker-compose.yml config -q
docker compose -f docker-compose.yml up -d --build
```

- 首次启动前检查：JWT 密钥文件存在且权限受控、`.env` 已替换默认口令、`docker compose -f docker-compose.yml --profile model config -q` 通过。
- 验证状态：`docker compose -f docker-compose.yml config -q` 与 `--profile model` 静态校验通过；后端/前端/Worker 镜像已本地构建；2026-12-23 已在本机 Docker Desktop 29.5.3 执行生产编排 `docker compose up -d`，14 个服务全部就绪（`migrate`、`minio-init` 正常退出 0）并通过 `smoke.sh`，Grafana 面板与 Alertmanager 告警已同时验证；云上部署待 P4-13（见文末「本地演练验证记录」）。

## CI

- `.github/workflows/ci.yml`：GitHub Actions，在 `main`、`dev`、`feature/*`、`fix/*`、`docs/*` 推送与面向 `main`/`dev` 的 PR 上执行后端 lint（Ruff、Black、isort）与 pytest、`tests/api` 接口自动化测试、前端 ESLint 与 Vitest 单测、类型检查与构建，以及 `deploy/scripts/` 全部脚本的 bash 语法检查（`bash -n`）。
- `.workflow/branch-pipeline.yml`：Gitee Go 分支流水线，执行相同检查（含 `tests/api` 与部署脚本语法检查）。

前端 ESLint 与 Vitest 已在 `frontend/package.json` 配置并由 CI 自动执行；后端 lint 使用 `backend/pyproject.toml` 现有配置；前端 `format:check` 由开发者在本地运行（命令见 `frontend/README.md`）。

## CI/CD 镜像发布与部署（P4-11）

在基础 CI 之上补充镜像构建、扫描、SBOM、条件推送与审批后部署骨架。本部分复用 P4-09 的 `deploy/docker/*.Dockerfile` 与 P4-10 的 `docker-compose.yml`。

### 1. 镜像发布流水线（`.github/workflows/release-images.yml`）

- **触发**：推送到 `main`，或手动 `workflow_dispatch`。
- **构建**：使用构建上下文为仓库根目录的 `deploy/docker/` Dockerfile，矩阵构建 `heritagelink-backend`、`heritagelink-worker`、`heritagelink-frontend`、`heritagelink-model-inference` 四个镜像，标签为 `sha-<12 位提交前缀>`；可通过仓库变量 `PIP_INDEX_URL`、`NPM_REGISTRY` 覆盖 Python、npm 镜像源。`model-inference` 镜像不包含模型权重，部署时由主机只读挂载。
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

### 4. 验证状态与限制

- **已做静态验证（2026-12-24 更新）**：`bash -n deploy/scripts/*.sh` 通过；`docker compose -f docker-compose.yml config -q`、`--profile model config -q` 与开发编排 `--profile reserved config -q` 通过；监控 YAML 解析通过；`lib.sh` 发布文件读写与非法引用/未知键拒绝通过本地构造测试；GitHub Actions 两个新工作流 YAML 可解析；本次新增的 `model-inference` 镜像与编排配置通过 `docker compose --profile model config -q` 静态校验。
- **已做本地演练验证（2026-12-23，Windows Docker Desktop 29.5.3，详见文末「本地演练验证记录」）**：生产编排 `docker compose up -d`、`smoke.sh`、`backup.sh`、`deploy.sh`（v1→v2）、`rollback.sh`、备份恢复流程均通过；通过本地 registry（`localhost:5000`）验证 `compose pull` 路径。演练中发现并修复 `deploy.sh`/`rollback.sh` 使用 `compose up --wait` 会被正常退出的一次性任务（`migrate`、`minio-init`）判为失败的问题，改为 `up -d` 后由 `lib.sh` 的 `wait_for_services` 轮询核心服务健康状态。
- **未执行 / 未验证**：未在 GitHub Actions 上实际运行 `deploy.yml`；`release-images.yml` 已在 `main` 实跑但因 Trivy 检出 CRITICAL 漏洞失败（2026-12-24 修复见下文），修复后的重新运行与 `model-inference` 镜像扫描尚未执行；未实际推送 GHCR；未在 ECS 上运行 `deploy.sh`、`rollback.sh`、`backup.sh`、`smoke.sh` 或 SSH 部署；`model-inference` 镜像未在本机构建/启动（2026-12-24 本会话 Docker 守护进程不可达）；域名 HTTPS、Grafana/Alertmanager 外部通知渠道未验证。
- **后续**：接入 ECS 后配置 Secrets 与 `production` 审批人，在主机完成首次 `docker compose up` 基线部署后，再验证一次发布与回滚演练；P4-04 UI 自动化与 P4-05 性能脚本尚未纳入本流水线，待联调环境可用后补充。

### 5. Release Images 失败原因与修复（2026-12-24）

- 实跑记录：GitHub Actions `Release Images` Run `51534236374`（`main`=`acf1b06`）中 backend、worker、frontend 三个镜像均在 `Scan image with Trivy (CRITICAL, fixed vulnerabilities)` 步骤以退出码 1 失败；产物 `trivy-*.sarif` 显示均为 CRITICAL 漏洞触发门禁：
  - backend / worker：`Pillow` 12.3.0，5 条 CRITICAL（修复版本 13.0.0），原约束 `Pillow>=10,<13` 阻止升级；
  - frontend：运行阶段 `nginx:1.27-alpine` 内 `brotli-libs` 1.1.0-r2、`libcrypto3` / `libssl3` 3.3.3-r0 共 3 条 CRITICAL（修复版本分别为 1.1.1-r0、3.3.7-r0）。
- 修复：`backend/pyproject.toml` 与 `model/requirements.txt` 调整为 `Pillow>=13.0.0,<14`；前端镜像运行阶段改用 `nginx:stable-alpine` 并执行 `apk upgrade --no-cache`；`Release Images` 矩阵加入 `model-inference` 镜像。
- 2026-12-24 复验：在分支上手动触发 Release Images 后，frontend 镜像已通过；backend / worker / model-inference 的 SARIF 仅剩 MEDIUM/LOW（均为 Python 基础镜像中的 `pip` 25.0.1），但 `aquasecurity/trivy-action@v0.35.0` 在 SARIF 格式下默认清空 `TRIVY_SEVERITY`（`limit-severities-for-sarif=false`），因此任何级别漏洞都会触发 `exit-code: 1`。工作流补充 `limit-severities-for-sarif: true`，使 SARIF 与门禁按 `severity: CRITICAL` 过滤；复验运行待再次触发确认。
- 验证状态：`docker compose` 配置静态校验通过；本机 Docker 无法连接 Docker Hub 拉取基础镜像，修复后的镜像扫描尚未完成最终确认，待 GitHub Actions 复验。

## 监控告警（P4-14）

生产编排内置 Prometheus、Grafana、Alertmanager 与 node / postgres / redis Exporter：

- **Prometheus**：`http://127.0.0.1:9090`（仅本机回环），抓取 `backend:8000/metrics`、三个 Exporter 与自身；告警规则见 `deploy/monitoring/alerts.yml`，告警路由到内部 `alertmanager:9093`。
- **Grafana**：`http://127.0.0.1:3001`（仅本机回环），管理员账号见 `.env` 的 `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD`。数据源（名称 `Prometheus`，uid `heritagelink-prometheus`）、面板提供器（`deploy/monitoring/grafana/provisioning/dashboards/heritagelink.yml`）与面板 `HeritageLink 运维总览`（`deploy/monitoring/grafana/dashboards/heritagelink-overview.json`）均由 provisioning 自动加载，无需手工导入。
- **Alertmanager**：仅编排内部网络可见，默认 receiver 未接入外部通知渠道（见「未配置项声明」）。

### 面板 `HeritageLink 运维总览`（uid `heritagelink-overview`）

| 分区 | 面板 | 指标来源（`GET /metrics`） |
| --- | --- | --- |
| HTTP 服务 | 请求速率（按路由）、响应耗时 P50 / P95 / P99、HTTP 5xx 错误率、请求状态码分布 | `http_requests_total`、`http_request_duration_seconds`（直方图） |
| 智能体 / LLM 用量与成本 | 调用速率（按模型与结果）、Token 消耗速率（tokens/min）、累计 Token、成本速率（元/小时）、累计成本（元） | `llm_calls_total`、`llm_tokens_total`、`llm_cost_cny_total` |
| 服务与依赖状态 | 后端抓取目标在线、PostgreSQL 在线、Redis 在线、监控抓取目标 UP / 总数 | `up`、`pg_up`、`redis_up` |
| 主机资源 | CPU 使用率、内存使用率、根分区磁盘可用空间 | `node_*`（node-exporter） |

- `llm_cost_cny_total` 仅在网关回传带 `cost` 的调用结果时产生；使用免费模型或未产生 cost 时成本面板会显示无数据，属预期，不代表 0 成本。
- 仪表盘只读展示，`allowUiUpdates: false`，改动以仓库 JSON 为准。

### 告警规则（`deploy/monitoring/alerts.yml`）

| 规则名 | 触发条件（表达式要点） | 持续时间 | 级别 |
| --- | --- | --- | --- |
| `BackendDown` | `up{job="backend"} == 0` | 1m | critical |
| `HighHttp5xxRate` | HTTP 5xx 占全部请求比例 > 5% | 5m | warning |
| `HighHttpLatencyP95` | HTTP 请求耗时的 P95 > 2s | 5m | warning |
| `HighLlmErrorRate` | LLM 调用失败率 > 20% | 5m | warning |
| `HostDiskSpaceWarning` | 根分区可用空间比例 < 25% | 5m | warning |
| `HostDiskSpaceCritical` | 根分区可用空间比例 < 15% | 5m | critical |

## 部署启动清单（P4-15）

适用于单机生产 / 演示部署（`docker-compose.yml`）。以下命令均在仓库根目录执行；命令中以 `docker compose --env-file .env -f docker-compose.yml` 显式指定环境文件，亦可使用部署脚本。

### 1. 前置条件

- Linux 主机或本机 Docker Desktop，Docker Engine 与 Docker Compose v2 可用；
- 宿主端口 `HTTP_PORT`（默认 80）、`127.0.0.1:9090`（Prometheus）、`127.0.0.1:3001`（Grafana）未被占用；
- 仓库已检出到目标版本；生产环境需准备公网域名与 HTTPS 终止（见「未配置项声明」）。

### 2. 准备 `.env` 与密钥（均已被 `.gitignore` 忽略，不入库）

1. 复制 `.env.example` 为 `.env` 并修改为生产值：
   - `APP_ENV=production`；`APP_BASE_URL`、`CORS_ORIGINS` 为公网可访问的 HTTPS 地址（校验禁止 `localhost`）；
   - 替换 `POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`MINIO_ROOT_PASSWORD`、`GRAFANA_ADMIN_PASSWORD`、`FILE_SIGNING_SECRET` 等全部口令与密钥；
   - 按需填写大模型网关变量 `LLM_BASE_URL`、`LLM_API_KEY` 及预算阈值（未配置 Key 时智能体降级，见「未配置项声明」）。
2. 生成 RS256 JWT 密钥对到 `deploy/secrets/`（生产强制 RS256，密钥文件路径由 `.env` 的 `JWT_PRIVATE_KEY_FILE` / `JWT_PUBLIC_KEY_FILE` 指定）：

```bash
mkdir -p deploy/secrets
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out deploy/secrets/jwt_private.pem
openssl rsa -pubout -in deploy/secrets/jwt_private.pem -out deploy/secrets/jwt_public.pem
chmod 600 deploy/secrets/jwt_private.pem
```

3. 静态校验：

```bash
bash -n deploy/scripts/*.sh
docker compose --env-file .env -f docker-compose.yml config -q
docker compose --env-file .env -f docker-compose.yml --profile model config -q
```

### 3. 首次启动与冒烟

```bash
docker compose --env-file .env -f docker-compose.yml up -d --build
bash deploy/scripts/smoke.sh
```

- `migrate` 一次性服务先执行 `alembic upgrade head`，完成后 `backend` / `worker` 才启动；
- `minio-init` 幂等创建并保持三个私有 Bucket：`heritage-works`、`heritage-derived`、`heritage-knowledge`；
- `smoke.sh` 检查 Nginx `/healthz`=`ok`、backend 容器内 `/health/live`、`/health/ready`（`status=ok`）、`/metrics` 均 200，以及 `nginx`、`backend`、`worker`、`postgres`、`redis`、`minio` 六个服务处于运行状态。

### 4. 验收入口

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| 站点（Nginx） | `http://127.0.0.1:${HTTP_PORT}`（正式环境经 HTTPS 反代） | SPA 静态资源与 `/api/`、`/ws/` 反向代理 |
| Prometheus | `http://127.0.0.1:9090` | Targets 与告警规则 |
| Grafana | `http://127.0.0.1:3001` | 面板 `HeritageLink 运维总览`，账号见 `.env` |
| Alertmanager | 编排内部 `alertmanager:9093` | 未发布到宿主端口 |

### 5. 发布与回滚

- 发布：`bash deploy/scripts/deploy.sh --version <版本> --backend-image <ref> --worker-image <ref> --frontend-image <ref>`（先执行 `backup.sh`，写 `deploy/releases/current.env` 并保留 `previous.env`，随后 `compose up --no-build --wait` 与冒烟；失败自动回滚到上一版本）。
- 手动回滚：`bash deploy/scripts/rollback.sh`（读取 `previous.env` 切回上一版本，冒烟通过后更新 `current.env`）。
- CI/CD 侧的镜像发布与手动审批部署见上文「CI/CD 镜像发布与部署（P4-11）」。

### 6. 备份与恢复

- 备份（`deploy.sh` 每次发布前自动执行；也可手动执行）：

```bash
bash deploy/scripts/backup.sh
```

产物：`deploy/backups/heritagelink-postgres-<UTC时间>.dump`（`pg_dump -Fc` 自定义格式）与同名 `.sha256` 校验文件，权限 600。

- 校验备份：

```bash
cd deploy/backups
sha256sum -c heritagelink-postgres-<UTC时间>.dump.sha256
cd ../..
```

- 恢复（人工步骤，脚本不自动执行）：

```bash
docker compose --env-file .env -f docker-compose.yml stop backend worker
docker compose --env-file .env -f docker-compose.yml exec -T postgres \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' \
  < deploy/backups/heritagelink-postgres-<UTC时间>.dump
docker compose --env-file .env -f docker-compose.yml start backend worker
bash deploy/scripts/smoke.sh
```

说明：先停 `backend` / `worker` 避免恢复期间写入；`--clean --if-exists` 会按备份内容重建对象；涉及不兼容的迁移变更时不自动执行 `alembic downgrade`，以最近备份为准人工处理。

## 未配置项声明（P4-15）

| 项目 | 现状 | 影响与处理建议 |
| --- | --- | --- |
| HTTPS / 域名 / 证书 | 编排内 Nginx 仅监听 HTTP 80，未内置 TLS 证书与 443 端口；`APP_BASE_URL` / `CORS_ORIGINS` 生产校验要求 HTTPS | 正式环境需在 Nginx 前增加 TLS 终止（云负载均衡 / 反向代理 / 扩展 `deploy/docker/nginx.conf` 并挂载证书），本地演练以 HTTP 访问 |
| ECS 云主机部署 | ECS 接入信息未收到，P4-12 云服务器环境准备与 P4-13 云上首次试部署未执行 | 本机 Docker 演练已覆盖编排与脚本；云上环境、安全组、备份目录与真实 HTTPS 冒烟需接入后补做 |
| Alertmanager 外部通知 | 仅配置默认 receiver（无邮件 / Webhook / IM 渠道），告警只出现在 Alertmanager 与 Prometheus UI | 按需在 `deploy/monitoring/alertmanager.yml` 增加 receiver 与路由后重载 |
| 模型推理镜像（`model-inference`） | 已提供 `deploy/docker/model-inference.Dockerfile` 与编排配置；镜像不含权重，需通过 `INFERENCE_WEIGHTS_HOST_DIR` 挂载有效权重目录 | 未挂载权重时 `/health/ready` 与 `/infer` 返回 503；真实 550 张数据集与经训练权重仍未就绪，`model` profile 默认关闭 |
| 大模型网关密钥与付费配置 | `.env` 未提供真实 `LLM_API_KEY` 时不调用外部模型；付费方案与 `LLM_PROVIDERS_JSON` 未启用 | 智能体调用按网关降级路径处理；启用付费前填写密钥并把 `LLM_BUDGET_ENABLED` 等预算项配齐 |
| GHCR 镜像推送与审批部署 | 需在 GitHub 仓库设置 `GHCR_PUSH_ENABLED`、`production` Environment 审批人与 `ECS_*` Secrets 后才实际推送 / 连接服务器 | 默认 dry-run 仅输出计划；未配置时 `release-images.yml` 降级为构建、扫描与 SBOM |
| 文档中的本地演练 | 单机编排与部署脚本已在本地 Docker Desktop 29.5.3 演练（2026-12-23），未在 ECS 执行；演练时官方 MinIO 镜像在当前网络不可得，用 Bitnami legacy MinIO 镜像本地代替 | 云上部署前按「部署启动清单」在目标主机复核端口、权限与密钥文件，并确认可拉取官方镜像 |

## 本地演练验证记录（2026-12-23）

环境：Windows + Docker Desktop 29.5.3（Docker Compose v5.1.4）；`backend` / `worker` 镜像由当前 `dev` 代码经 `deploy/docker/*.Dockerfile` 重建（pip 使用阿里云镜像）；前端镜像为 2026-12-21 构建的旧版镜像（未重建，仅验证 Nginx 静态服务与 `/healthz`）。当前网络无法访问 Docker Hub 且常用镜像源缺少官方 MinIO 镜像，演练时以 Bitnami legacy MinIO 镜像在本地打标签为 `minio/minio:latest`、`minio/mc:latest` 代替（同一 MinIO server / mc 命令；官方 `minio/minio` 镜像本身未验证）；镜像发布源使用本地 `registry:2`（`localhost:5000`）。

| 步骤 | 结果 |
| --- | --- |
| `docker compose --env-file .env -f docker-compose.yml config -q`（含 `--profile model`） | 通过 |
| `docker compose ... up -d` | 14 个服务创建；`migrate` 执行 `alembic upgrade head` 至 `0001_initial_schema` 后退出 0；`minio-init` 创建 `heritage-works`、`heritage-derived`、`heritage-knowledge` 后退出 0；`backend`、`nginx`、`postgres`、`redis`、`minio` healthy，其余服务运行中 |
| `bash deploy/scripts/smoke.sh` | 通过（`/healthz`=`ok`，`/health/live`、`/health/ready`、`/metrics` 均 200，六个核心服务运行中） |
| `bash deploy/scripts/backup.sh` 与 `sha256sum -c` | 通过（生成 `deploy/backups/heritagelink-postgres-<UTC>.dump` 与 `.sha256`，校验 OK） |
| `bash deploy/scripts/deploy.sh --version drill-v1 ...` | 修复等待逻辑后通过：备份 → 写 `current.env` → pull → 启动 → `wait_for_services` → 冒烟 → 成功 |
| `deploy.sh --version drill-v2 ...` | 通过；`previous.env`=drill-v1、`current.env`=drill-v2 |
| `bash deploy/scripts/rollback.sh` | 通过；`current.env`=drill-v1、`failed.env`=drill-v2，运行镜像回到 drill-v1，冒烟通过 |
| 备份恢复（停 `backend`/`worker` → `pg_restore --clean --if-exists --no-owner` → 启动 → 冒烟） | 通过 |
| Prometheus Targets | 5 个抓取目标（backend、node-exporter、postgres-exporter、redis-exporter、prometheus）全部 up；`/metrics` 可见 `http_requests_total`、`http_request_duration_seconds_bucket` 等指标 |
| Prometheus 规则与 Alertmanager | 6 条规则 health ok；停掉 backend 约 100s 后 `BackendDown` 转 firing 并送达 Alertmanager（active），恢复后回到 inactive |
| Grafana | 11.4.0 运行正常；数据源 `Prometheus`（uid `heritagelink-prometheus`）；面板 `HeritageLink 运维总览`（uid `heritagelink-overview`，folder HeritageLink，20 个 panel）自动加载 |
| Nginx | `/healthz` 返回 `ok`；`/` 返回 SPA 首页 200；`/api/health/live` 经 Nginx 反代 200 |

未在本次演练中覆盖：GitHub Actions 实跑、GHCR 推送、ECS/SSH 部署、HTTPS/域名、官方 MinIO 镜像、前端新镜像重建、`model` profile 启动（待 P2-22）。
