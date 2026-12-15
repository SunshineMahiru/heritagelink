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
| CI/CD | Gitee Go + GitHub Actions |
| 监控 | Prometheus + Grafana |

## 项目结构

```
├── docs/               # 可公开项目文档
├── frontend/           # 前端源码（Vue 3 + TS）
├── backend/            # 后端源码（FastAPI）
├── model/              # 模型训练、评估与推理
├── data/               # 数据说明与知识库（原始/处理后数据不入库）
├── deploy/             # 部署配置与脚本
├── tests/              # 跨模块测试脚本
├── .env.example        # 环境变量示例（草案，不含真实凭据）
└── CONTRIBUTING.md     # 贡献指南
```

## 参与贡献

开发与提交规范见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [AGENTS.md](AGENTS.md)。

## 课程信息

- **课程**：企业级开发综合实训（冬季集训）
- **融合课程**：数据挖掘与分析 + 云服务开发 + 互联网产品测试
- **选题方向**：大模型智能体 + 非遗文化传承

## 许可证

待确定