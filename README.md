<p align="center">
  <img src="./assets/heritagelink-banner.png" width="800" alt="HeritageLink banner: 遗脉 HeritageLink — 非遗技艺智能传承与市场对接平台">
</p>

<h1 align="center">HeritageLink (遗脉)</h1>

<p align="center">An intelligent inheritance and market-matching platform for Chinese intangible cultural heritage crafts.</p>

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

## Overview

HeritageLink is an AI-assistant platform for inheritors of intangible cultural heritage, focused on ceramics and embroidery. The planned workflow covers work analysis, craft improvement guidance, market matching, and marketing publishing.

**Current stage:** the repository provides minimal FastAPI and Vue 3 skeletons, a Docker Compose development environment, and base CI pipelines. Core business features are still under development.

## Highlights

| Highlight | Why it matters |
| --- | --- |
| One-command development stack | `bash deploy/scripts/dev-up.sh` starts PostgreSQL 16 + PgVector, Redis 7 with AOF, MinIO initialized with three private buckets, and the backend and frontend dev servers. |
| Measured service health | PostgreSQL checks both readiness and the `vector` extension; Redis, MinIO, backend, and frontend each define health checks. |
| Clear frontend and backend foundations | Vue 3 + TypeScript + Vite + Element Plus + Pinia on the frontend; FastAPI + Pydantic v2 on the backend, with `/health/live` available. |
| Automated quality checks | GitHub Actions and Gitee Go run backend Ruff, Black, isort, and pytest, frontend ESLint and Vitest, frontend type-check/build, and syntax checks for the deploy scripts. |
| Open-source license | Apache License 2.0 with a repository-local LICENSE file. |

## Architecture

Development topology from `docker-compose.dev.yml`:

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

The `worker` and `model-inference` services are under the `reserved` Compose profile with Dockerfiles under `deploy/docker/`; `model-inference` does not include model weights and requires a read-only weights mount before it becomes ready.

## Quick Start

Prerequisites: Docker Desktop or Docker Engine with Docker Compose v2, and a running Docker daemon.

```bash
git clone git@github.com:SunshineMahiru/heritagelink.git
cd heritagelink
bash deploy/scripts/dev-up.sh
```

The script waits for the core services to become healthy, then creates the `heritage-works`, `heritage-derived`, and `heritage-knowledge` private buckets. Check the backend live probe:

```bash
curl http://localhost:8000/health/live
```

Expected response:

```json
{"status":"ok"}
```

Open `http://localhost:5173` for the frontend dev server. Stop the environment with:

```bash
bash deploy/scripts/dev-down.sh
```

The stop script keeps named volumes. See [deploy/README.md](./deploy/README.md) for service details, health checks, and optional services.

## Tech Stack

The repository currently ships minimal frontend and backend skeletons, the development Compose stack, and base CI. The table below records the target stack from the project documents:

| Layer | Technology |
| --- | --- |
| Frontend | Vue 3 + TypeScript + Vite + Element Plus + Pinia |
| Backend | FastAPI + SQLAlchemy 2.0 + Pydantic v2 |
| Agent | LangChain + LangGraph |
| Database | PostgreSQL 16 + PgVector |
| Cache | Redis 7 |
| Object storage | MinIO / cloud OSS |
| LLMs | DeepSeek-V3 + Qwen-VL |
| Image model | EfficientNet-B0 + SE attention + Grad-CAM |
| Containerization | Docker + Docker Compose |
| CI/CD | Gitee Go + GitHub Actions |
| Monitoring | Prometheus + Grafana |

## Project Structure

```text
├── assets/                 # README visual assets
├── backend/                # FastAPI backend skeleton
├── frontend/               # Vue 3 + TypeScript frontend skeleton
├── model/                  # Model training, evaluation, and inference (upcoming)
├── data/                   # Data notes and knowledge base (raw/processed data excluded)
├── deploy/                 # Development scripts, init SQL, and deployment notes
├── tests/                  # Cross-module test scripts
├── docs/                   # Public project documentation
├── docker-compose.dev.yml  # Local development stack
├── .github/workflows/      # GitHub Actions CI
├── .workflow/              # Gitee Go pipeline
├── .env.example            # Environment variable template (no real credentials)
├── CONTRIBUTING.md         # Contribution guide
├── AGENTS.md               # Project development guidelines
└── LICENSE                 # Apache License 2.0
```

## Planned Capabilities

- **Smart analysis:** upload work photos to identify craft categories, analyze style features, and assess craft complexity.
- **Craft improvement:** retrieve the intangible heritage knowledge base and generate improvement suggestions and learning paths.
- **Market matching:** recommend buyers and sales channels based on work features and market data.
- **Marketing and publishing:** generate multiple marketing copy versions for inheritors to confirm and publish.

## Documentation

| Topic | What it covers | Link |
| --- | --- | --- |
| Local development | Compose services, scripts, health checks, and optional services | [deploy/README.md](./deploy/README.md) |
| Contributing | Contribution workflow, commit format, and checks | [CONTRIBUTING.md](./CONTRIBUTING.md) |
| Development guidelines | Project structure, code style, testing, and security rules | [AGENTS.md](./AGENTS.md) |
| Defect management | Issue template, severity levels, workflow, and statistics conventions | [docs/testing/defect-management.md](./docs/testing/defect-management.md) |

## Contributing

Read [CONTRIBUTING.md](./CONTRIBUTING.md) and [AGENTS.md](./AGENTS.md) before contributing.

## Course Context

- **Course:** Comprehensive Enterprise Development Training (Winter Bootcamp)
- **Integrated courses:** Data Mining and Analysis, Cloud Service Development, Internet Product Testing
- **Topic:** LLM agents and intangible cultural heritage

## License

Licensed under the [Apache License 2.0](./LICENSE).
