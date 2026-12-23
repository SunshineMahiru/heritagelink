# frontend

遗脉前端（Vue 3 + TypeScript + Vite + Element Plus + Pinia + Vue Router）。

P0 仅桌面端 1920×1080（Chrome / Edge 最新版），按 P1-10 原型实现；移动端 375×667 为 P1，不在本轮范围。

## 当前页面与任务

| 页面                     | 路由                     | 任务                       | 状态                                                                                                                           |
| ------------------------ | ------------------------ | -------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| 登录 / 注册              | `/login`                 | P3-15                      | 已实现：传承人/买家字段差异、验证码 60s 重发倒计时、注册自动登录                                                               |
| 作品管理列表（只读）     | `/works`                 | P3-20                      | 已实现：筛选、状态标签、分页、进入报告/进度                                                                                    |
| 作品上传                 | `/works/upload`          | P3-16                      | 已实现：1–9 张、主图标记/排序、前端压缩 ≤1MB 后上传、保存草稿/提交分析                                                         |
| 分析报告                 | `/works/:workId/report`  | P3-17、P3-37、P3-25        | 已实现：任务进度与流式片段、断线轮询补偿提示、置信度三档提示、Grad-CAM 三视图、VL 五维雷达图、降级占位、改进建议               |
| 市场匹配与定价确认       | `/works/:workId/market`  | P3-18                      | 已实现：市场趋势、匹配买家（match_id/匹配理由）、数据截止时间与非实时声明、成本/工时、定价建议、确认定价（analyzed → matched） |
| 文案确认与发布           | `/works/:workId/publish` | P3-19、P3-25（智能体会话） | 已实现：生成 ≥2 版文案、智能体会话 WebSocket 进度与轮询补偿、草稿编辑保存（40903 旧确认失效提示）、站内发布与外部手工一键复制  |
| 买家端作品浏览与搜索     | `/buyer/works`           | P3-22                      | 已实现：仅已发布作品、关键词/工艺/子类/风格/价格筛选与排序、分页                                                               |
| 买家端作品详情与对接意向 | `/buyer/works/:workId`   | P3-23                      | 已实现：图片轮播/缩略图、公开分析摘要、对接意向表单（意向说明、联系方式、数量、期望单价、期望交付日期）与 pending 提示         |

## 目录结构

```text
src/
├── api/            # 统一请求层（Token、幂等键、错误处理、单飞刷新）与接口模块
│   ├── http.ts
│   ├── auth.ts
│   ├── works.ts
│   ├── ws.ts
│   └── types.ts
├── components/     # 布局、Grad-CAM 视图、VL 五维雷达图（含降级占位）
├── composables/    # useTaskProgress / useAgentSessionProgress：WebSocket 票据连接、断线轮询补偿
├── router/         # 路由与登录守卫、路由懒加载
├── stores/         # Pinia：认证状态（Access Token 仅存内存，刷新依赖 HttpOnly Cookie）
├── utils/          # 图片校验与压缩、状态/置信度映射、任务事件归并、错误格式化
├── views/          # 登录注册、作品管理、作品上传、分析报告、市场匹配、文案发布、买家端浏览/详情
└── styles/         # 全局基础样式
```

## 本地运行

```bash
cd frontend
npm ci
npm run dev
```

开发服务端口 5173，`/api` 代理到 `VITE_API_PROXY_TARGET`（默认 `http://localhost:8000`）。

## 脚本

| 命令                   | 说明                                           |
| ---------------------- | ---------------------------------------------- |
| `npm run dev`          | 启动 Vite 开发服务（`/api` 代理到后端）        |
| `npm run build`        | `vue-tsc --noEmit` 类型检查 + Vite 生产构建    |
| `npm run type-check`   | 仅 TypeScript / Vue 类型检查                   |
| `npm run lint`         | ESLint 检查（`--max-warnings=0`，CI 自动执行） |
| `npm run test`         | Vitest 单次运行（CI 自动执行）                 |
| `npm run test:watch`   | Vitest 监听模式                                |
| `npm run format`       | Prettier 写入格式化                            |
| `npm run format:check` | Prettier 仅检查不改写                          |

> 提交前建议执行 `npm run lint && npm run test && npm run format:check && npm run build`；CI 当前通过 `--if-present` 自动执行 `npm run lint`、`npm run test` 与 `npm run build`，`format:check` 尚未接入 CI。

## 实现约定

- 接口统一走 `/api/v1`，按接口规范 v1.3 解包 `{ code, message, data, request_id }`；错误提示不泄露内部实现。
- Access Token 仅保存在内存中；页面刷新时通过 `POST /auth/refresh`（HttpOnly Cookie）恢复会话，单飞刷新失败才跳转登录。
- 创建作品、提交分析等副作用请求携带 `Idempotency-Key`。
- 图片在前端校验 jpg/png/webp 与 ≤5MB，并通过多轮质量/尺寸压缩至 ≤1MB 后上传；服务端仍独立校验。
- 置信度处理：≥0.8 自动接受；0.6（含）～0.8（不含）标记“建议确认”；<0.6 请用户确认工艺类型。
- Grad-CAM 与 VL 五维评价缺数据或降级时显示占位说明，不虚构热力图或评分。
- Element Plus 组件按需注册（仅注册实际使用的组件）+ 路由懒加载：主 chunk 由约 1,028 kB 降至约 467 kB，构建不再出现 >500kB 警告（P3-36）。
- 角色路由：传承人/管理员进入 `/works` 系列页面，买家进入 `/buyer/works` 系列页面；无权限访问自动回到各自首页。

## 规范

遵循仓库根目录的 `AGENTS.md` 与 `CONTRIBUTING.md`；组件名使用 PascalCase，文件名使用 kebab-case。
