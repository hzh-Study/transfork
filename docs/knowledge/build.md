# 前端构建配置

> 生成时间：2026-12-27
> 扫描角色：init_scan_frontend-meta（子任务 2：构建配置扫描）
> 配置位置：构建配置位于**仓库根**（`vite.config.ts`、`package.json`、`tsconfig.json`、`postcss.config.cjs`、`tailwind.config.cjs`），源码位于 `frontend/src/`，HTML 入口为根 `index.html`。

## 核心字段（供 propose 环境校验 + verify dev server 启动）

| 字段 | 值 | 说明 / 来源 |
| :--- | :--- | :--- |
| 包管理器 | `npm` | 根目录存在 `package-lock.json`；无 `yarn.lock`、无 `pnpm-lock.yaml`（`frontend/package-lock.json` 为空占位 lock，不参与判断） |
| Node 版本要求 | **未找到**（package.json 无 `engines`；README.md 未检出 Node 版本声明；未传入 project entry） | 兜底链三处均未声明 → `<!-- TODO: 待确认 -->`。参考：CI 固定 Node 22（来源：`docs/knowledge/architecture.md` 第 1.1/1.3 节后端扫描） |
| dev server 命令 | `npm run dev` | lock 文件为 npm → 前缀 `npm run`；scripts 中存在 `dev`（无 `start`/`serve`） |
| dev server 端口 | `5173` | `vite.config.ts` `server.port: 5173`；同时固定 `server.host: '127.0.0.1'`（仅监听本机回环） |

## package.json scripts（前端相关）

| 脚本 | 命令 | 说明 |
| :--- | :--- | :--- |
| `dev` | `vite --host 127.0.0.1` | 开发服务器（端口由 vite.config.ts 决定为 5173） |
| `build` | `vue-tsc --noEmit && vite build` | 类型检查 + 生产构建，产物输出 `dist/`（默认 Vite outDir） |
| `typecheck` | `vue-tsc --noEmit` | 仅类型检查 |
| `lint` | `eslint frontend/src frontend/e2e --ext .ts,.vue && node scripts/check-e2e-skips.mjs` | 纯检查；修复用 `lint:fix` |
| `test:e2e` | `playwright test` | 裸跑会清空本地开发库——日常用下面两条 |
| `test:e2e:isolated` | `node scripts/run-isolated-e2e.mjs` | 真后端 Playwright（隔离库 + 端口清理），本地日常用 |
| `test:e2e:mock` | `node scripts/run-mock-e2e.mjs` | Playwright + Mock API（无 Python/Docker） |

## vite.config.ts 详情

### 插件

- `@vitejs/plugin-vue`（唯一插件；无 eslint-plugin-vue2 之类的构建期 lint 插件）

### 开发服务器

```ts
server: {
  host: '127.0.0.1',
  port: 5173,
  proxy: {
    '/api': {
      target: process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000',
      changeOrigin: true,
    },
  },
}
```

- **端口**：5173，仅监听 `127.0.0.1`
- **代理规则**：`/api` → `process.env.API_PROXY_TARGET`（默认 `http://127.0.0.1:8000`），`changeOrigin: true`
- **缓存目录**：`cacheDir: 'frontend/.vite-cache'`（每棵工作树独立，避免多树并发 dev/build 互踩共享 node_modules/.vite 缓存；不入库）

### 环境变量加载方式

- Vite 配置内直接读取 `process.env.API_PROXY_TARGET`（shell 环境变量），**未检出 `.env` / `.env.*` 文件**（根与 frontend/ 均无）→ 其余运行时环境变量由后端侧持有，前端无 `import.meta.env.*` 定制命名空间配置 → `<!-- TODO: 待确认 -->`

### 别名配置

- **无**：`vite.config.ts` 未配置 `resolve.alias`；`tsconfig.json` 也无 `paths`。源码内均为相对路径导入。

### 代码分割策略

- **未显式配置**：无 `build.rollupOptions.output.manualChunks`、无动态 import 分包定制 → 使用 Vite/Rollup 默认策略。`<!-- TODO: 待确认 -->`

### 优化策略

| 策略 | 状态 |
| :--- | :--- |
| Tree shaking | Vite 生产构建默认开启（ESM 静态结构） |
| 代码压缩 | esbuild 默认 minify |
| gzip / brotli 预压缩 | 未检出（无 `vite-plugin-compression` 等） → `<!-- TODO: 待确认 -->` |
| CDN | 未检出（依赖全部本地打包，无 external 配置） → `<!-- TODO: 待确认 -->` |

## tsconfig.json 要点

- `strict: true`、`target: ES2022`、`moduleResolution: Bundler`、`noEmit: true`
- `include`：`frontend/src/**/*.{ts,vue}`、`frontend/e2e/**/*.ts`、`vite.config.ts`、`playwright.config.ts`

## PostCSS / Tailwind

- `postcss.config.cjs`：`tailwindcss` + `autoprefixer`
- `tailwind.config.cjs`：`content: ['./index.html', './frontend/src/**/*.{vue,js,ts,jsx,tsx}']`，`theme.extend` 为空、无插件、**无 `darkMode` 配置**（默认 `media`，但源码未检出暗色用法，详见 style.md）

## 与其他端的边界

- 后端不参与前端构建（FastAPI 仅在 dev 期被 Vite proxy 转发）
- E2E（Playwright）配置在根 `playwright.config.ts`，与 Vite 构建解耦
