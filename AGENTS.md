# AGENTS.md — 项目开发规范

## 项目概述

- **项目名称**：遗脉（HeritageLink）——非遗技艺智能传承与市场对接平台
- **聚焦工艺**：陶瓷 + 刺绣
- **平台形态**：双端（传承人端 + 买家端）
- **核心能力**：大模型智能体驱动的作品分析、技艺提升、市场匹配、营销发布

## 技术栈

- 前端：Vue 3 + TypeScript + Vite + Element Plus + Pinia
- 后端：FastAPI + SQLAlchemy 2.0 + Pydantic v2
- 智能体：LangChain + LangGraph
- 数据库：PostgreSQL 16 + PgVector
- 缓存：Redis 7
- 大模型：DeepSeek-V3（核心推理）+ 通义千问-VL（多模态）
- 图像模型：EfficientNet-B0 + SE 注意力 + Grad-CAM

## 目录结构

```
├── docs/               # 可公开项目文档
├── frontend/           # 前端源码（Vue 3 + TS）
├── backend/            # 后端源码（FastAPI）
├── model/              # 模型训练、评估与推理
├── data/               # 数据集与知识库（原始/处理后数据不提交 Git）
├── deploy/             # 部署配置与脚本
├── tests/              # 跨模块测试脚本
├── .env.example        # 环境变量示例（草案，不含真实凭据）
├── CONTRIBUTING.md     # 贡献指南
└── README.md
```

具体子目录与模块随功能实现逐步创建，避免保留空占位目录。

## 代码规范

### Python（后端与模型）

- 遵循 PEP 8
- 使用类型提示（Type Hints）
- 使用 Black 格式化（行宽 120）
- 使用 isort 排序导入
- 使用 Ruff 做静态检查

### TypeScript（前端）

- 遵循 Vue 3 官方风格指南
- 使用 ESLint + Prettier
- 组件名使用 PascalCase
- 文件名为 kebab-case

## 测试要求

- 接口测试：pytest，覆盖正常、参数异常、权限异常三类场景
- UI 自动化：Playwright，覆盖至少两条核心业务流程
- 性能测试：Locust，覆盖至少一个核心接口
- 缺陷管理：仓库 Issue，包含复现步骤、严重等级、修复状态

## 安全要求

- 密钥、令牌不得硬编码进仓库
- 使用环境变量或配置文件管理敏感信息
- 对外接口具备限流、参数校验、防重放措施
- 实现基于角色的访问控制（RBAC）
