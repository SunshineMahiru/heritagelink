<p align="center">
  <img src="./assets/heritagelink-banner.png" width="800" alt="遗脉 HeritageLink 横幅：非遗技艺智能传承与市场对接平台">
</p>

<h1 align="center">遗脉（HeritageLink）</h1>

<p align="center">非遗技艺智能传承与市场对接平台。</p>

<p align="center">
  <a href="./README.md">English</a> | <a href="./README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-22C55E?style=flat-square" alt="License: Apache 2.0"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/FastAPI-0.115%2B-3776AB?style=flat-square" alt="FastAPI 0.115+">
  <img src="https://img.shields.io/badge/Vue-3-3776AB?style=flat-square" alt="Vue 3">
  <img src="https://img.shields.io/badge/PostgreSQL-16%20%2B%20PgVector-3776AB?style=flat-square" alt="PostgreSQL 16 + PgVector">
</p>

## 项目概览

遗脉是一个面向非遗传承人的智能助手平台，聚焦陶瓷与刺绣，规划覆盖“作品分析→技艺提升→市场匹配→营销发布”全链路，帮助传承人实现技艺传承与市场触达。

**当前阶段**：仓库已提供最小 FastAPI 与 Vue 3 前后端骨架、Docker Compose 开发环境和基础 CI 流水线，核心业务功能仍在开发中。

## 要点

| 要点 | 说明 |
| --- | --- |
| 一键启动开发环境 | `bash deploy/scripts/dev-up.sh` 启动 PostgreSQL 16 + PgVector、开启 AOF 的 Redis 7、初始化三个私有 Bucket 的 MinIO，以及前后端开发服务。 |
| 可度量的服务健康检查 | PostgreSQL 同时检查服务就绪与 `vector` 扩展；Redis、MinIO、后端和前端均定义健康检查。 |
| 清晰的前后端基础 | 前端采用 Vue 3 + TypeScript + Vite + Element Plus + Pinia；后端采用 FastAPI + Pydantic v2，已提供 `/health/live`。 |
| 自动化质量检查 | GitHub Actions 与 Gitee Go 执行后端 Ruff、Black、isort、pytest，前端 ESLint 与 Vitest 单测、类型检查与构建，以及部署脚本语法检查。 |
| 开源许可证 | 采用 Apache License 2.0，许可证文件位于仓库根目录。 |

## 开发环境拓扑

`docker-compose.dev.yml` 对应的开发环境拓扑：

```text
┌────────────────────────────── Docker Compose dev ──────────────────────────────┐
│                                                                                │
│  ┌────────────┐    /api    ┌────────────┐                                      │
│  │  frontend  │───────────▶│  backend   │                                      │
│  │   :5173    │            │   :8000    │                                      │
│  └────────────┘            └─────┬──────┘                                      │
│                                  │                                             │
│            ┌─────────────────────┼─────────────────────┐                       │
│            ▼                     ▼                     ▼                       │
│     ┌────────────┐       ┌────────────┐      ┌────────────┐   ┌─────────────┐  │
│     │  postgres  │       │   redis    │      │   minio    │◀──│  minio-init │  │
│     │   :5432    │       │   :6379    │      │ :9000/:9001│   │  3 buckets  │  │
│     │  pgvector  │       │    AOF     │      │  private   │   │  (one-shot) │  │
│     └────────────┘       └────────────┘      └────────────┘   └─────────────┘  │
│                                                                                │
│  reserved profile:                                                              │
│  ┌───────────────────────┐            ┌───────────────────────────┐            │
│  │ worker                │            │ model-inference   :8100   │            │
│  └───────────────────────┘            └───────────────────────────┘            │
└────────────────────────────────────────────────────────────────────────────────┘
```

`worker` 与 `model-inference` 为 `reserved` Compose profile 下的可选服务，镜像由 `deploy/docker/` 下对应 Dockerfile 构建；`model-inference` 不含模型权重，需只读挂载有效权重目录后才会就绪。

## 快速开始

前置条件：已安装并启动 Docker Desktop（或 Docker Engine + Docker Compose v2）。

```bash
git clone git@github.com:SunshineMahiru/heritagelink.git
cd heritagelink
bash deploy/scripts/dev-up.sh
```

脚本会等待核心服务健康后创建 `heritage-works`、`heritage-derived`、`heritage-knowledge` 三个私有 Bucket。检查后端存活探针：

```bash
curl http://localhost:8000/health/live
```

预期响应：

```json
{"status":"ok"}
```

前端开发服务地址为 `http://localhost:5173`。停止环境：

```bash
bash deploy/scripts/dev-down.sh
```

停止脚本保留命名卷。服务清单、健康检查和可选服务说明见 [deploy/README.md](./deploy/README.md)。

## 技术栈

仓库当前已提供最小前后端骨架、开发环境编排与基础 CI；下表记录项目文档中的目标技术栈：

| 层次 | 技术 |
| --- | --- |
| 前端 | Vue 3 + TypeScript + Vite + Element Plus + Pinia |
| 后端 | FastAPI + SQLAlchemy 2.0 + Pydantic v2 |
| 智能体 | LangChain + LangGraph |
| 数据库 | PostgreSQL 16 + PgVector |
| 缓存 | Redis 7 |
| 对象存储 | MinIO / 云 OSS |
| 大模型 | DeepSeek-V3 + Qwen-VL |
| 图像模型 | EfficientNet-B0 + SE 注意力 + Grad-CAM |
| 容器化 | Docker + Docker Compose |
| CI/CD | Gitee Go + GitHub Actions |
| 监控 | Prometheus + Grafana |

## 项目结构

```text
├── assets/                 # README 视觉资源
├── backend/                # FastAPI 后端骨架
├── frontend/               # Vue 3 + TypeScript 前端骨架
├── model/                  # 模型训练、评估与推理（后续）
├── data/                   # 数据说明与知识库（原始/处理后数据不入库）
├── deploy/                 # 开发脚本、初始化 SQL 与部署说明
├── tests/                  # 跨模块测试脚本
├── docs/                   # 可公开项目文档
├── docker-compose.dev.yml  # 本地开发环境编排
├── .github/workflows/      # GitHub Actions CI
├── .workflow/              # Gitee Go 流水线
├── .env.example            # 环境变量示例（不含真实凭据）
├── CONTRIBUTING.md         # 贡献指南
├── AGENTS.md               # 项目开发规范
└── LICENSE                 # Apache License 2.0
```

## 功能规划

- **智能分析**：上传作品照片，识别工艺类型、分析风格特征、评估工艺复杂度。
- **技艺提升**：检索非遗技艺知识库，生成个性化改进建议与学习路径。
- **市场匹配**：基于作品特征与市场数据，推荐买家与销售渠道。
- **营销发布**：自动生成多版本营销文案，由传承人确认后发布。

## 文档导航

| 主题 | 内容 | 链接 |
| --- | --- | --- |
| 本地开发 | Compose 服务、启动脚本、健康检查与可选服务 | [deploy/README.md](./deploy/README.md) |
| 参与贡献 | 贡献流程、提交格式与检查要求 | [CONTRIBUTING.md](./CONTRIBUTING.md) |
| 开发规范 | 项目结构、代码风格、测试与安全要求 | [AGENTS.md](./AGENTS.md) |
| 缺陷管理 | Issue 模板、严重等级、修复流程与统计口径 | [docs/testing/defect-management.md](./docs/testing/defect-management.md) |

## 参与贡献

参与贡献前请阅读 [CONTRIBUTING.md](./CONTRIBUTING.md) 与 [AGENTS.md](./AGENTS.md)。

## 课程信息

- **课程**：企业级开发综合实训（冬季集训）
- **融合课程**：数据挖掘与分析 + 云服务开发 + 互联网产品测试
- **选题方向**：大模型智能体 + 非遗文化传承

## 许可证

本项目采用 [Apache License 2.0](./LICENSE)。
