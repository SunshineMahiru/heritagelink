<p align="center">
  <img src="./assets/heritagelink-banner.png" width="800" alt="HeritageLink banner: AI-assistant platform for Chinese intangible cultural heritage crafts">
</p>

<h1 align="center">HeritageLink (遗脉)</h1>

<p align="center">An AI-assistant platform for Chinese intangible cultural heritage crafts, focused on ceramics and embroidery.</p>

<p align="center">
  <a href="./README.md">English</a> | <a href="./README.zh-CN.md">简体中文</a>
</p>

<p align="center"><a href="./LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-22C55E?style=flat-square" alt="License: Apache 2.0"></a> <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square" alt="Python 3.11+"> <img src="https://img.shields.io/badge/FastAPI-0.115%2B-3776AB?style=flat-square" alt="FastAPI 0.115+"> <img src="https://img.shields.io/badge/Vue-3-3776AB?style=flat-square" alt="Vue 3"> <img src="https://img.shields.io/badge/PostgreSQL-16%20%2B%20PgVector-3776AB?style=flat-square" alt="PostgreSQL 16 + PgVector"> <a href="https://github.com/SunshineMahiru/heritagelink/actions/workflows/ci.yml"><img src="https://github.com/SunshineMahiru/heritagelink/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a></p>

## Overview

HeritageLink is an AI-assistant platform for inheritors of intangible cultural heritage, focused on ceramics and embroidery. Its workflow covers work analysis, craft improvement guidance, market matching, and marketing publishing, helping inheritors pass on their craft skills and reach the market.

The repository now implements the main inheritor and buyer pages, FastAPI endpoints, background worker, and image model training and inference services. Local development and single-host deployment are both provided through Docker Compose, with lint, test, and build checks configured in GitHub Actions and Gitee Go. Model weights, dataset images, and production credentials are not included in the repository.

Public repository mirrors: [GitHub](https://github.com/SunshineMahiru/heritagelink) and [Gitee](https://gitee.com/theangelnextdoor/heritagelink).

## Highlights

| Highlight | Why it matters |
| --- | --- |
| Workflows for inheritors and buyers | Inheritor pages cover work upload, analysis reports, market pricing, and copy publishing; buyer pages cover search, work details, and purchase interests, with role-based route guards. |
| Analysis results with visual evidence | Reports show confidence levels, Grad-CAM views, and a five-dimension visual-language radar chart, with clear fallback states when model or external vision outputs are unavailable. |
| Human confirmation before pricing and publishing | Market views show data cutoffs and non-real-time notices, pricing requires confirmation, and generated copy drafts are edited and confirmed before publishing on the platform. |
| AI assistant with resumable sessions | The built-in state-graph runtime supports tool calls, checkpoints, interruption for user confirmation, and resume, with WebSocket progress updates and polling fallback in the frontend. |
| One-command development stack and CI | `bash deploy/scripts/dev-up.sh` starts PostgreSQL 16 + pgvector, Redis 7, MinIO, backend, and frontend with health checks; GitHub Actions and Gitee Go run backend, frontend, and model checks. |

## Architecture

The development stack comes from `docker-compose.dev.yml`; production services are defined separately in `docker-compose.yml`.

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

In `docker-compose.dev.yml`, `worker`, `model-inference`, and `model-embedding` belong to the `reserved` profile and are not started by `dev-up.sh`. In production Compose, Nginx serves the frontend and proxies `/api/` and `/ws/`; model services are enabled separately with `docker-compose.model.yml --profile model`.

`model-inference` does not contain model weights. It mounts `INFERENCE_WEIGHTS_HOST_DIR` read-only and becomes ready only after the weight manifest and SHA-256 checks pass. `model-embedding` loads `BAAI/bge-base-zh-v1.5` from a model cache volume or an offline model directory.

External large language models are called through the backend's OpenAI-compatible `LLMGateway`, with model names and endpoints supplied through environment variables.

## Quick Start

Prerequisites: Git, a Bash-compatible shell (such as Git Bash on Windows), and Docker Desktop or Docker Engine with Docker Compose v2 running.

Run the development stack and apply database migrations on a fresh database (`dev-up.sh` itself does not run migrations):

```bash
git clone https://github.com/SunshineMahiru/heritagelink.git
cd heritagelink
bash deploy/scripts/dev-up.sh
docker compose -f docker-compose.dev.yml exec backend alembic upgrade head
```

The script creates the `heritage-works`, `heritage-derived`, and `heritage-knowledge` private buckets after the core services become healthy. Check the backend probes:

```bash
curl http://localhost:8000/health/live
curl http://localhost:8000/health/ready
```

Expected responses:

```json
{"status":"ok"}
```

```json
{"status":"ok","checks":{"database":"ok"}}
```

Open `http://localhost:5173` for the frontend dev server. Stop the environment with `bash deploy/scripts/dev-down.sh`; named volumes are kept.

Account note: database migration creates tables but no users. In development, the `stub` verification channel keeps random codes in process memory rather than returning or logging them, so password login requires an existing account. See [deploy/README.md](./deploy/README.md) for account seeding and service details.

## Tech Stack

| Layer | Technology |
| --- | --- |
| Frontend | Vue 3 + TypeScript + Vite + Element Plus + Pinia + Vue Router |
| Backend | FastAPI + SQLAlchemy 2.0 + Pydantic v2 + Alembic |
| Agent | Custom async `StateGraph` with checkpoints/resume + tool registry + OpenAI-compatible LLM gateway |
| Database | PostgreSQL 16 + PgVector |
| Cache | Redis 7 |
| Object storage | MinIO (S3) or local file storage |
| LLMs | Configurable OpenAI-compatible providers (Zhipu `glm-4-*` / `glm-4v-*` defaults in `.env.example`), with primary/fallback model settings |
| Image model | EfficientNet-B0 + SE with cascade subtype heads + Grad-CAM; ViT-based style features |
| Knowledge retrieval | Knowledge chunking + optional BGE (`BAAI/bge-base-zh-v1.5`) embeddings + pgvector with keyword fallback |
| Containerization | Docker + Docker Compose |
| CI/CD | Gitee Go + GitHub Actions (including release-image scanning and SBOM workflow) |
| Monitoring | Prometheus + Grafana + Alertmanager |

## Project Structure

```text
├── assets/                 # README visual assets
├── backend/                # FastAPI backend, agent runtime, LLM gateway, and Alembic migrations
├── frontend/               # Vue 3 + TypeScript frontend
├── model/                  # Model data pipeline, training, evaluation, and inference services
├── data/                   # Dataset manifests, knowledge metadata, and seed data
├── deploy/                 # Deployment scripts, Dockerfiles, monitoring, and deployment docs
├── tests/                  # Cross-module API, UI, performance, and fault tests
├── docs/                   # Public project documentation
├── docker-compose.dev.yml  # Local development stack
├── docker-compose.yml      # Single-host production stack
├── docker-compose.model.yml# Optional model services override
├── docker-compose.tls.yml  # Optional HTTPS override
├── .github/workflows/      # GitHub Actions workflows
├── .workflow/              # Gitee Go pipeline
├── .env.example            # Environment variable template (no real credentials)
├── CONTRIBUTING.md         # Contribution guide
├── AGENTS.md               # Project development guidelines
└── LICENSE                 # Apache License 2.0
```

## Capabilities

- **Work analysis:** upload work photos to classify craft and subtype, review confidence, Grad-CAM heatmaps, visual-language evaluation, and improvement suggestions. The UI shows a degradation state when a model or external vision service is unavailable.
- **Craft improvement:** combine intangible cultural heritage knowledge search and agent tools to provide craft improvement suggestions and learning references for inheritors.
- **Market matching:** show market trends, matching results, and pricing suggestions based on work features and market data, with data cutoff and non-real-time notices.
- **Marketing and publishing:** generate multiple copy drafts for the inheritor to edit and confirm before publishing on the platform; external channels use manual copy.

## Current Scope

- **Model metrics:** since 2026-12-28 21:29 production has been switched to the v5 weights (`efficientnet_b0_se-v5`, trained on v3 data), with subtype Top-1 **0.7901 (64/81, below the 0.80 target and disclosed as such)** and macro-F1 **0.7746** on the 81-image test set, in exchange for better embroidery subgroup Top-1 (0.6216) and Xiang embroidery recall (0.60). The earlier v4 Top-1 **0.8148 (66/81)** is a historical reference only (weights backed up for rollback). Model weights and original images are not committed to Git.
- **Data and annotation:** 152 of the 550 training/evaluation images are Met Open Access CC0 images. The reuse licenses of the other 398 public-web images have not been individually verified and are documented for non-commercial course training and evaluation only. Independent human cross-checking on 40 sampled images reached **62.5% (25/40) strict agreement**, below the original 90% target. (152/398 is the v2 split; v3 later tightened the demo CC0 whitelist to **121 images**, with the other **429** web images restricted to internal training/evaluation only.)
- **External services:** LLM-based analysis, visual evaluation, and vector retrieval depend on external LLM configuration and the optional inference/embedding services. The default development script does not start model services, and generative features follow their fallback paths when an external LLM is not configured.
- **Production deployment:** the production SMS/email verification gateway is not connected (`50301` when sending codes). HTTPS certificates, a public domain, external alert receivers, and cloud deployment secrets must be supplied by the operator; unverified cloud steps are listed in [deploy/README.md](./deploy/README.md).

## Documentation

| Topic | What it covers | Link |
| --- | --- | --- |
| Local development and deployment | Compose services, scripts, health checks, model services, TLS, and deployment steps | [deploy/README.md](./deploy/README.md) |
| Dataset and model notes | Taxonomy, dataset provenance and limits, model design, and evaluation results | [docs/model/数据集与模型说明.md](./docs/model/数据集与模型说明.md) |
| Contributing | Contribution workflow, commit format, and checks | [CONTRIBUTING.md](./CONTRIBUTING.md) |
| Development guidelines | Project structure, code style, testing, and security rules | [AGENTS.md](./AGENTS.md) |
| Defect management | Issue template, severity levels, workflow, and statistics conventions | [docs/testing/defect-management.md](./docs/testing/defect-management.md) |

## Contributing

Read [CONTRIBUTING.md](./CONTRIBUTING.md) and [AGENTS.md](./AGENTS.md) before contributing. Submit changes through a PR/MR with the purpose, main changes, and actual verification results. Commit titles use English `type(scope): subject` with a Chinese body explaining the reason and scope, and do not include attribution trailers or tool signatures.

## Course Context

- **Course:** Comprehensive Enterprise Development Training (Winter Bootcamp)
- **Integrated courses:** Data Mining and Analysis, Cloud Service Development, Internet Product Testing
- **Topic:** LLM agents and intangible cultural heritage

## License

Licensed under the [Apache License 2.0](./LICENSE).
