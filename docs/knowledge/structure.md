# 前端项目结构

> 生成时间：2026-12-27
> 扫描角色：init_scan_frontend-meta（子任务 3：项目结构分析）
> 形态：**单仓 fullstack-separated**——前端源码在 `frontend/src/`，但构建/工具配置全部位于**仓库根**（非独立子包，无 monorepo 工具链）。

## 顶层目录树（深度 2-3）

```
transfork/
├── index.html                  # Vite HTML 入口（script → /frontend/src/main.ts）
├── package.json                # 根 package.json：统一 npm scripts + 依赖（name: offresume）
├── package-lock.json           # npm lock（包管理器判定依据）
├── vite.config.ts              # Vite 配置（server/proxy/cacheDir）
├── tsconfig.json               # TS 配置（strict，include frontend/src + e2e）
├── eslint.config.mjs           # ESLint flat config（src + e2e）
├── tailwind.config.cjs         # Tailwind content 指向 index.html + frontend/src
├── postcss.config.cjs          # postcss: tailwindcss + autoprefixer
├── playwright.config.ts        # E2E 配置（chromium）
├── scripts/                    # 仓库级脚本（e2e 运维、后端测试包装、门禁检查）
├── frontend/
│   ├── src/                    # 前端源码（见下）
│   ├── e2e/                    # Playwright 测试（34 spec + helpers.ts + mock-model.ts）
│   └── .vite-cache/            # 每工作树独立 vite 缓存（不入库）
└── backend/                    # FastAPI（本扫描不展开）
```

## frontend/src/ 目录与职责

```
frontend/src/
├── main.ts                     # 应用入口：createApp + Pinia + router + ElementPlus，样式加载顺序注释
├── App.vue                     # 根组件（含全局布局壳）
├── router.ts                   # vue-router 路由表
├── style.css                   # Tailwind 指令（base/components/utilities）+ #app 最小样式
├── views/                      # 页面组件（15 个 *View.vue，按业务域一一对应路由）
├── components/                 # 复用组件（5 个：导航、销毁面板、锁定遮罩、历史对话框、建议评审对话框）
├── stores/                     # Pinia store（7 个，camelCase .ts）
├── domain/                     # 后端 API 封装 + 领域模块（27 个：21 个 *-api.ts + 类型/纯逻辑 .ts）
└── styles/                     # 设计系统样式（tokens / components / overlays / element-plus-apple）
```

| 目录 | 职责 | 命名约定 |
| :--- | :--- | :--- |
| `views/` | 路由页面组件，按业务域拆分（ResumeIntake / AtsCheck / Diagnosis / Results / Matching …） | **PascalCase** `.vue`（`*View.vue` 后缀） |
| `components/` | 跨页面复用组件（AppNavigation、InstanceLockOverlay、各类 Dialog/Panel） | **PascalCase** `.vue` |
| `stores/` | Pinia 组合式 store（resume、instance、suggestions、jobTargets…） | **camelCase** `.ts` |
| `domain/` | 后端接口封装（`*-api.ts` 统一 fetch 封装）+ 领域类型与纯逻辑（`resume.ts`、`role-rules.ts`、`suggestion-diff.ts`、`stall-retry.ts` 等） | **kebab-case** `.ts` |
| `styles/` | 设计令牌与组件/浮层/EP 主题覆盖 CSS | **kebab-case** `.css` |
| `e2e/` | Playwright spec（`*.spec.ts`）+ 共享夹具 `helpers.ts`、`mock-model.ts` | **kebab-case** `.spec.ts` |

## 入口链

1. `index.html`（根）→ `<script type="module" src="/frontend/src/main.ts">`
2. `frontend/src/main.ts` → 挂载 `App.vue`，注册 Pinia、vue-router、Element Plus；样式加载顺序：Element Plus 基础 → Tailwind（style.css）→ Apple 设计系统（tokens/components/overlays）→ EP 主题覆盖（`element-plus-apple.css`）
3. `frontend/src/router.ts` → 页面路由表（对应 `views/`）

## monorepo 子包结构

- **无**：未检出 pnpm-workspace.yaml / lerna / nx / turborepo 配置；`frontend/package-lock.json` 为空占位（lockfileVersion 3、`packages: {}`），依赖统一由根 `package.json` 管理。
- 仓库根 `package.json` 同时承载前端 scripts 与后端测试包装脚本（`test:backend:*`），是唯一 Node 依赖入口。
