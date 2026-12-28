<p align="center">
  <img src="./assets/heritagelink-banner.png" width="800" alt="遗脉 HeritageLink 横幅：非遗技艺智能传承与市场对接平台">
</p>

<h1 align="center">遗脉（HeritageLink）</h1>

<p align="center">非遗技艺智能传承与市场对接平台。</p>

<p align="center">
  <a href="./README.md">English</a> | <a href="./README.zh-CN.md">简体中文</a>
</p>

<p align="center"><a href="./LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-22C55E?style=flat-square" alt="License: Apache 2.0"></a> <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square" alt="Python 3.11+"> <img src="https://img.shields.io/badge/FastAPI-0.115%2B-3776AB?style=flat-square" alt="FastAPI 0.115+"> <img src="https://img.shields.io/badge/Vue-3-3776AB?style=flat-square" alt="Vue 3"> <img src="https://img.shields.io/badge/PostgreSQL-16%20%2B%20PgVector-3776AB?style=flat-square" alt="PostgreSQL 16 + PgVector"> <a href="https://github.com/SunshineMahiru/heritagelink/actions/workflows/ci.yml"><img src="https://github.com/SunshineMahiru/heritagelink/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI 状态"></a></p>

## 项目概览

遗脉是一个面向非遗传承人的智能助手平台，聚焦陶瓷与刺绣，业务覆盖“作品分析→技艺提升→市场匹配→营销发布”全链路，帮助传承人实现技艺传承与市场触达。

仓库目前已经实现了主要的传承人端和买家端页面、FastAPI 接口、后台 Worker 以及图像模型训练与推理服务。本地开发和单机部署都提供了 Docker Compose 编排，GitHub Actions 与 Gitee Go 配置了代码检查、测试和构建流水线。模型权重、数据集图片和生产凭据不包含在仓库中。

公开仓库地址：[GitHub](https://github.com/SunshineMahiru/heritagelink) 与 [Gitee](https://gitee.com/theangelnextdoor/heritagelink)。

## 要点

| 要点 | 说明 |
| --- | --- |
| 传承人端与买家端流程 | 传承人端覆盖作品上传、分析报告、市场定价与文案发布，买家端覆盖作品搜索、详情查看与对接意向，前后端均按角色做访问控制。 |
| 带可视化依据的分析报告 | 报告页展示置信度分档、Grad-CAM 热力图与五维视觉语言雷达图；模型或外部视觉服务结果不可用时，页面给出明确的降级提示。 |
| 定价与发布需人工确认 | 市场页标明数据截止时间与非实时属性，定价需要确认后生效；营销文案生成多版草稿，由传承人修改并确认后在站内发布。 |
| 可恢复的智能体会话 | 内置自研状态图运行时，支持工具调用、检查点保存、人工确认中断与恢复执行；前端通过 WebSocket 接收进度，断线时可轮询补偿。 |
| 一键开发环境与持续集成 | `bash deploy/scripts/dev-up.sh` 启动带健康检查的 PostgreSQL 16 + PgVector、Redis 7、MinIO、后端和前端；GitHub Actions 与 Gitee Go 执行后端、前端和模型检查。 |

## 系统结构

开发环境拓扑来自 `docker-compose.dev.yml`，单机生产部署的服务定义在 `docker-compose.yml`。

```text
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│ Web client: Vue 3 SPA (inheritor / buyer / admin)                                         │
└───────────────────────────────────────────┬───────────────────────────────────────────────┘
                                            │ HTTP / WebSocket
                                            ▼
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│ FastAPI backend :8000 (via Nginx in prod; Vite :5173 in dev)                              │
│ REST /api/v1/*, WebSocket, /health/* and /metrics                                         │
└───────────────────────────────────────────────────────────────────────────────────────────┘

Runtime dependencies:
┌───────────────────┐   ┌───────────────────┐   ┌───────────────────┐   ┌───────────────────┐
│ PostgreSQL 16     │   │ Redis 7           │   │ MinIO or local    │   │ LLM gateway       │
│ + pgvector        │   │ cache, queue      │   │ file storage      │   │ OpenAI-compatible │
│                   │   │                   │   │                   │   │ external API      │
└───────────────────┘   └───────────────────┘   └───────────────────┘   └───────────────────┘

Jobs and optional model services (not started by dev-up.sh):
┌───────────────────────────┐   ┌───────────────────────────┐   ┌───────────────────────────┐
│ Worker                    │   │ model-inference :8100     │   │ model-embedding :8101     │
│ reads jobs from           │   │ ONNX / PyTorch            │   │ BGE embeddings            │
│ Redis queue               │   │ weights mounted           │   │ model cache or            │
│                           │   │ read-only                 │   │ offline dir               │
└───────────────────────────┘   └───────────────────────────┘   └───────────────────────────┘
```

在 `docker-compose.dev.yml` 中，`worker`、`model-inference` 和 `model-embedding` 属于 `reserved` profile，默认不会由 `dev-up.sh` 启动。生产编排由 Nginx 提供前端页面并反向代理 `/api/` 和 `/ws/`，模型服务通过 `docker-compose.model.yml --profile model` 单独启用。

`model-inference` 镜像不包含模型权重，只读挂载 `INFERENCE_WEIGHTS_HOST_DIR` 后，需通过权重清单与 SHA-256 校验才会就绪。`model-embedding` 从模型缓存卷或离线目录加载 `BAAI/bge-base-zh-v1.5`。

外部大语言模型通过后端基于 OpenAI 兼容协议的 `LLMGateway` 调用，接口地址和模型名由环境变量配置。

## 快速开始

前置条件：已安装 Git、可用的 Bash 环境（Windows 可使用 Git Bash），并启动 Docker Desktop 或 Docker Engine（含 Docker Compose v2）。

启动开发环境，并在新数据库上执行建表迁移（`dev-up.sh` 本身不执行迁移）：

```bash
git clone https://github.com/SunshineMahiru/heritagelink.git
cd heritagelink
bash deploy/scripts/dev-up.sh
docker compose -f docker-compose.dev.yml exec backend alembic upgrade head
```

核心服务健康后，脚本会创建 `heritage-works`、`heritage-derived` 和 `heritage-knowledge` 三个私有 Bucket。检查后端探针：

```bash
curl http://localhost:8000/health/live
curl http://localhost:8000/health/ready
```

预期响应依次为：

```json
{"status":"ok"}
```

```json
{"status":"ok","checks":{"database":"ok"}}
```

前端开发服务地址为 `http://localhost:5173`。执行 `bash deploy/scripts/dev-down.sh` 可停止环境并保留命名卷。

账号说明：数据库迁移只建表，不会创建用户。开发环境的 `stub` 验证码通道把随机验证码保存在进程内存中，不向页面返回也不写日志，因此密码登录需要已有账号。账号预建方法与服务细节见 [deploy/README.md](./deploy/README.md)。

## 技术栈

| 层次 | 技术 |
| --- | --- |
| 前端 | Vue 3 + TypeScript + Vite + Element Plus + Pinia + Vue Router |
| 后端 | FastAPI + SQLAlchemy 2.0 + Pydantic v2 + Alembic |
| 智能体 | 自研异步 `StateGraph`（支持检查点与中断恢复）+ 工具注册表 + OpenAI 兼容 LLM 网关 |
| 数据库 | PostgreSQL 16 + PgVector |
| 缓存 | Redis 7 |
| 对象存储 | MinIO（S3）或本地文件存储 |
| 大模型 | 可配置的 OpenAI 兼容服务商（`.env.example` 默认配置智谱 `glm-4-*` / `glm-4v-*`），支持主备模型设置 |
| 图像模型 | EfficientNet-B0 + SE 与级联子类分类头 + Grad-CAM；ViT 风格特征 |
| 知识检索 | 知识切片 + 可选 BGE（`BAAI/bge-base-zh-v1.5`）向量模型 + PgVector 存储与关键词回退 |
| 容器化 | Docker + Docker Compose |
| CI/CD | Gitee Go + GitHub Actions（含镜像发布扫描与 SBOM 工作流） |
| 监控 | Prometheus + Grafana + Alertmanager |

## 项目结构

```text
├── assets/                 # README 视觉资源
├── backend/                # FastAPI 后端、智能体运行时、LLM 网关与 Alembic 迁移
├── frontend/               # Vue 3 + TypeScript 前端
├── model/                  # 模型数据处理、训练、评估与推理服务
├── data/                   # 数据集清单、知识库元数据与静态种子数据
├── deploy/                 # 部署脚本、Dockerfile、监控配置与部署文档
├── tests/                  # 跨模块接口、UI、性能与故障测试
├── docs/                   # 公开项目文档
├── docker-compose.dev.yml  # 本地开发环境编排
├── docker-compose.yml      # 单机生产环境编排
├── docker-compose.model.yml# 可选模型服务覆盖配置
├── docker-compose.tls.yml  # 可选 HTTPS 覆盖配置
├── .github/workflows/      # GitHub Actions 工作流
├── .workflow/              # Gitee Go 流水线
├── .env.example            # 环境变量模板（不含真实凭据）
├── CONTRIBUTING.md         # 贡献指南
├── AGENTS.md               # 开发规范
└── LICENSE                 # Apache License 2.0
```

## 核心能力

- **作品分析**：上传作品照片后识别工艺类型与子类，给出置信度、Grad-CAM 热力图、视觉评价和改进建议；模型或外部视觉服务不可用时，页面显示对应的降级状态。
- **技艺提升**：结合非遗知识库检索和智能体工具调用，为传承人提供工艺改进建议与学习参考。
- **市场匹配**：基于作品特征与市场数据展示市场趋势、匹配结果和定价建议，并标明数据截止时间与非实时属性。
- **营销发布**：生成多版本营销文案，由传承人修改并确认后发布到站内；站外渠道使用手动复制文案。

## 当前范围与限制

- **模型指标**：当前生产自 2026-12-28 21:29 起切换为 v5 权重（`efficientnet_b0_se-v5`，v3 清洗数据），其 81 张留出测试集子类 Top-1 为 **0.7901（64/81，未达 0.80 目标线，如实披露）**、macro-F1 为 **0.7746**，换取刺绣子群 Top-1 0.6216 与湘绣召回 0.60 的方向性改善；此前 v4（v2 数据）Top-1 **0.8148（66/81）** 仅作历史达标对照，权重已备份可回滚；权重和原始图片不随仓库提交。
- **数据与标注**：550 张训练评估图片中有 152 张为 Met CC0 图片，其余 398 张公开网页图片的许可未逐一核实，仅用于课程非商业训练与评估；40 张抽样图片的独立人工严格一致率为 **62.5%（25/40）**，未达到原定的 90% 目标。（152/398 为 v2 口径；后续 v3 数据集已将演示 CC0 白名单收紧至 **121 张**，其余 **429 张**网页图仅限内部训练评估、不投屏不外传。）
- **外部服务依赖**：大模型分析、视觉评价和向量检索依赖外部 LLM 配置及可选的推理/Embedding 服务。默认开发脚本不启动模型服务，未配置外部大模型时相关生成能力按降级路径处理。
- **生产部署**：生产短信/邮件验证码网关尚未接入（发码返回 `50301`）；HTTPS 证书、正式域名、外部告警通知和云上部署密钥需部署方自行配置，未实测的云上步骤见 [deploy/README.md](./deploy/README.md)。

## 文档导航

| 主题 | 内容 | 链接 |
| --- | --- | --- |
| 本地开发与部署 | Compose 服务、启动脚本、健康检查、模型服务、TLS 与部署步骤 | [deploy/README.md](./deploy/README.md) |
| 数据集与模型说明 | 分类体系、数据来源与限制、模型设计与评估结果 | [docs/model/数据集与模型说明.md](./docs/model/数据集与模型说明.md) |
| 参与贡献 | 贡献流程、提交格式与检查要求 | [CONTRIBUTING.md](./CONTRIBUTING.md) |
| 开发规范 | 项目结构、代码风格、测试与安全要求 | [AGENTS.md](./AGENTS.md) |
| 缺陷管理 | Issue 模板、严重等级、修复流程与统计口径 | [docs/testing/defect-management.md](./docs/testing/defect-management.md) |

## 参与贡献

参与贡献前请阅读 [CONTRIBUTING.md](./CONTRIBUTING.md) 与 [AGENTS.md](./AGENTS.md)。代码或文档改动通过 PR/MR 提交，说明改动目的、主要变更与实际执行的验证结果。提交标题使用英文 `type(scope): subject`，正文用中文说明修改原因与影响范围，不添加 attribution trailer 或工具签名。

## 课程背景

- **课程**：企业级开发综合实训（冬季集训）
- **融合课程**：数据挖掘与分析 + 云服务开发 + 互联网产品测试
- **选题方向**：大模型智能体 + 非遗文化传承

## 许可证

本项目采用 [Apache License 2.0](./LICENSE)。
