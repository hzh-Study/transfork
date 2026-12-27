# 前端分层架构约束

> 来源：`docs/knowledge/structure.md` / `architecture.md`（当前行为与目录约定）+ 模板基线；评审时以兼容演进为主（brownfield）。
> 项目形态：Vue 3 SPA，源码在 `frontend/src/`，构建/工具配置在仓库根。

## 四层架构（本项目实际目录映射）

```
┌──────────────────────────────────────────────┐
│  Views / Pages（frontend/src/views/）         │  路由层：15 个 *View.vue，页面组装
├──────────────────────────────────────────────┤
│  Components（frontend/src/components/）       │  组件层：跨页复用 UI（Dialog/Overlay/Nav）
├──────────────────────────────────────────────┤
│  Stores / Domain（stores/ + domain/）         │  逻辑层：Pinia + *-api 封装 + 纯逻辑模块
├──────────────────────────────────────────────┤
│  Services / APIs（frontend/src/domain/*-api.ts）│  服务层：原生 fetch 封装后端 REST
└──────────────────────────────────────────────┘
```

> 本项目无独立 `composables/`、`hooks/` 目录；可复用业务逻辑落在 `domain/` 纯模块（如 `suggestion-diff.ts`、`stall-retry.ts`、`role-rules.ts`）与 Pinia store actions 中。

## 依赖规则（只能下层依赖上层）

- ✅ Views → Components → Stores/Domain → domain/*-api
- ✅ Views → Stores → domain/*-api
- ✅ Components → Stores / domain/*-api（简单场景）
- ❌ domain/*-api 不能反向依赖 Views/Components/Stores
- ❌ Views 不直接写 `fetch(...)`（一律经 `domain/*-api.ts`）
- ❌ 循环依赖（尤其 store 之间：见 `docs/knowledge/state.md` 跨 Store 关系白名单）

## 各层职责

### Views 层（`frontend/src/views/`）
- 路由级页面组件（PascalCase `*View.vue`，与 `router.ts` 15 条路由一一对应）
- 组装子组件、驱动 store actions、页面级交互状态
- **不包含**对后端 URL 的直接拼接；**不包含**跨页可复用的纯 UI 单元（应下沉 components/）

### Components 层（`frontend/src/components/`）
- 纯 UI 渲染 + Props/Emits 契约（如 `SuggestionReviewDialog` 的 `modelValue`）
- 跨页面复用；禁止新增业务 API 调用
- 现有 5 个组件 + `App.vue` 根壳；命名 PascalCase 与文件名一致

### Stores 层（`frontend/src/stores/`，Pinia）
- 全局/跨组件状态与 actions（7 个 store，camelCase `.ts`）
- 调用 `domain/*-api.ts`，不直接 `fetch`
- 局部 UI 状态（loading/dialog open 等）优先留在 View/Component 内

### Domain / Services 层（`frontend/src/domain/`）
- `*-api.ts`：后端 REST 封装（统一 `apiBase = import.meta.env.VITE_API_BASE_URL ?? "/api"`）
- 领域类型与纯逻辑 `.ts`（kebab-case）
- 错误解析（FastAPI `detail`）与数据变换；**不含** UI 渲染与 Pinia store 定义

## 样式与入口边界

- 样式：`frontend/src/styles/` 设计系统 + `style.css` Tailwind；响应式断点集中在 `overlays.css`（见 `main.ts` 加载顺序注释）
- 应用入口：根 `index.html` → `frontend/src/main.ts` → `App.vue` + Pinia + router + Element Plus
- 构建配置：仓库根 `vite.config.ts` / `tsconfig.json` / `eslint.config.mjs`（非 frontend/ 子包）
