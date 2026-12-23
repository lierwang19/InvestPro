# InvestPro Frontend

InvestPro（MyInvestmentSystem）的 Vue 3 + TypeScript + Vite 前端单页应用。项目总览、部署方式与后端启动说明见仓库根目录 [README.md](../../README.md)（[English](../../README.en.md)）。

## 环境要求

- Node.js 24（依赖与脚本定义见 [package.json](package.json)）

## 常用开发命令

在 `web/frontend/` 目录下执行：

```bash
# 安装依赖（按 package-lock.json 锁定版本）
npm ci

# 启动 Vite 开发服务器（默认 http://localhost:5173）
npm run dev

# TypeScript 类型检查与生产构建（vue-tsc -b && vite build）
npm run build

# 运行前端单元测试（vitest run）
npm test
```

其他辅助脚本（见 [package.json](package.json)）：`npm run preview`（预览生产构建）、`npm run test:watch`、`npm run test:coverage`、`npm run build:tdx-preview`。

## 开发环境 `/api` 代理

[vite.config.ts](vite.config.ts) 将 `/api` 请求代理至 `http://localhost:8001`，与本地后端默认监听地址 `127.0.0.1:8001` 一致（启动后端：`uvicorn web.backend.main:app --reload --host 127.0.0.1 --port 8001`，详见根目录 [README.md](../../README.md)）。
