# 构建规范

> 来源：`docs/knowledge/build.md` / `architecture.md` 扫描事实 + 模板基线。
> 工具链：npm + Vite 7 + vue-tsc；配置在**仓库根**（非 frontend/ 子包）。

## 包管理与脚本

| 项 | 值 |
|---|---|
| 包管理器 | npm（根 `package-lock.json`；无 yarn/pnpm lock） |
| 开发 | `npm run dev` → `vite --host 127.0.0.1`（端口 5173，见 `vite.config.ts`） |
| 类型检查 | `npm run typecheck` → `vue-tsc --noEmit` |
| 生产构建 | `npm run build` → `vue-tsc --noEmit && vite build` → 默认 `dist/` |
| Lint | `npm run lint`（修复：`npm run lint:fix`） |

**禁止**：绕过 `vue-tsc` 直接宣称类型安全；裸 `npm run test:e2e`（会清空本地开发库，日常用 `test:e2e:isolated` / `test:e2e:mock`）。

## 环境变量

- Vite 配置内读取 shell 环境变量：`API_PROXY_TARGET`（默认 `http://127.0.0.1:8000`）
- 业务侧 API 前缀：`import.meta.env.VITE_API_BASE_URL ?? "/api"`（各 `domain/*-api.ts`）
- **禁止在源码中硬编码**后端绝对地址或环境相关密钥
- 未检出 `.env.*` 文件；如新增环境文件，须与 `vite.config.ts` / 文档同步（<!-- TODO: 待确认 --> 是否引入）

## 开发服务器与代理

```ts
server: {
  host: '127.0.0.1',
  port: 5173,
  proxy: { '/api': { target: process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000', changeOrigin: true } },
}
cacheDir: 'frontend/.vite-cache'  // 每工作树独立，不入库
```

## 代码分割与产物

- **当前**：未配置 `manualChunks` / 路由懒加载（15 条路由均为静态 import）——属现状，不是必须保持的硬规则；引入懒加载属可评审的优化项
- 产物：`dist/`（Vite 默认 outDir）；Tree Shaking 依赖 ESM 默认开启
- 未检出预压缩插件 / CDN external（依赖本地打包）
- **禁止**：为“优化”擅自改 `cacheDir`、代理目标语义或把构建挪进 `frontend/` 子包而不改根配置与文档

## 与其他端边界

- 后端不参与前端构建；dev 期仅经 Vite proxy 转发 `/api`
- E2E：`playwright.config.ts` 在仓库根，与 Vite 构建解耦
- CI frontend job：Vue 属性保全检查 + Node 22 + `npm run lint` + `npm run build`
