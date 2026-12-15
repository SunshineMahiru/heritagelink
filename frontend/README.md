# frontend

遗脉前端（Vue 3 + TypeScript + Vite + Element Plus + Pinia）最小可运行骨架。

## 当前文件

- `index.html`：页面入口
- `vite.config.ts`：Vite 配置与 `/api` 开发代理
- `tsconfig.json`：TypeScript 配置
- `src/main.ts`：应用启动入口
- `src/App.vue`：根组件占位
- `src/env.d.ts`：Vite 类型声明

## 本地运行

```bash
cd frontend
npm install
npm run dev
```

其他脚本：`npm run build`、`npm run type-check`。

## 规范

遵循仓库根目录的 `AGENTS.md` 与 `CONTRIBUTING.md`；组件名使用 PascalCase，文件名使用 kebab-case。
