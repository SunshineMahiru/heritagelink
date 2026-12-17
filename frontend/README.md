# frontend

遗脉前端（Vue 3 + TypeScript + Vite + Element Plus + Pinia）最小可运行骨架。

## 当前文件

- `index.html`：页面入口
- `vite.config.ts`：Vite 配置与 `/api` 开发代理
- `vitest.config.ts`：Vitest 单元测试配置（jsdom 环境）
- `eslint.config.js`：ESLint Flat Config（JavaScript + TypeScript + Vue 规则，配合 Prettier 关闭格式类规则冲突）
- `.prettierrc.json` / `.prettierignore`：Prettier 格式化配置
- `tsconfig.json`：TypeScript 配置
- `src/main.ts`：应用启动入口
- `src/App.vue`：根组件占位
- `src/App.spec.ts`：根组件渲染冒烟测试（Vitest + Vue Test Utils）
- `src/env.d.ts`：Vite 类型声明

## 本地运行

```bash
cd frontend
npm install
npm run dev
```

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

## 规范

遵循仓库根目录的 `AGENTS.md` 与 `CONTRIBUTING.md`；组件名使用 PascalCase，文件名使用 kebab-case。
