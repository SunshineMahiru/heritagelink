# 遗脉（HeritageLink）

> 非遗技艺智能传承与市场对接平台

## 项目简介

遗脉是一个面向非遗传承人的智能助手平台，覆盖"作品分析→技艺提升→市场匹配→营销发布"全链路。平台以大模型智能体为核心，结合细粒度图像识别模型，帮助非遗传承人实现技艺传承与市场触达。

**聚焦工艺**：陶瓷、刺绣

## 核心功能

- **智能分析**：上传作品照片，自动识别工艺类型、分析风格特征、评估工艺复杂度
- **技艺提升**：检索非遗技艺知识库，生成个性化改进建议与学习路径
- **市场匹配**：基于作品特征与市场数据，智能推荐买家与销售渠道
- **营销发布**：自动生成多版本营销文案，传承人确认后一键发布

## 技术架构

| 层次 | 技术 |
|------|------|
| 前端 | Vue 3 + TypeScript + Vite + Element Plus |
| 后端 | FastAPI + SQLAlchemy 2.0 + Pydantic v2 |
| 智能体 | LangChain + LangGraph |
| 数据库 | PostgreSQL 16 + PgVector |
| 缓存 | Redis 7 |
| 对象存储 | MinIO / 云 OSS |
| 大模型 | DeepSeek-V3 + 通义千问-VL |
| 图像模型 | EfficientNet-B0 + SE 注意力 + Grad-CAM |
| 容器化 | Docker + docker-compose |
| CI/CD | GitHub Actions |
| 监控 | Prometheus + Grafana |

## 项目结构

```
├── docs/               # 项目文档
│   ├── requirements/   # 需求文档
│   ├── design/         # 设计文档
│   └── research/       # 调研资料
├── frontend/           # 前端源码
├── backend/            # 后端源码
├── model/              # 数据模型（训练、评估、推理）
├── data/               # 数据集与知识库
├── deploy/             # 部署配置
├── tests/              # 测试脚本
└── docker-compose.yml  # 一键启动
```

## 课程信息

- **课程**：企业级开发综合实训（冬季集训）
- **融合课程**：数据挖掘与分析 + 云服务开发 + 互联网产品测试
- **选题方向**：大模型智能体 + 非遗文化传承

## 许可证

待确定