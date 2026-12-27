# 组件开发规约

> 来源：`docs/knowledge/components.md` 实际组件清单 + `structure.md` 命名约定 + 模板基线。
> 当前规模：**21 个 `.vue`**（15 views + 5 components + App.vue）；深度组件以 dialog/overlay 为主。

## 组件命名

- **PascalCase** 文件名与组件名一致：`SuggestionReviewDialog.vue`、`ResumeIntakeView.vue`
- 页面组件：`*View.vue` 后缀，与 `router.ts` 路由一一对应（15 条）
- 复用组件放 `frontend/src/components/`；页面放 `frontend/src/views/`
- **禁止**：kebab-case 组件文件名、无业务含义的 `NewComponent1`、views 与 components 混放

> linter：`docs/harness/linters/invariant-check.py` 对违规命名做 WARNING。

## Props / Emits 设计

1. **Props 数量**：单组件尽量 ≤ 7 个；超过优先拆分或改用对象/ slot
2. **显隐与表单**：对话框类沿用项目既有 `modelValue` + `update:modelValue`（v-model）模式（见 `SuggestionReviewDialog`、`ResumeHistoryDialog`）
3. **回调命名**：`on` + 语义（项目内已有 `destroyed` 等 emits——新组件优先 `onXxx` 或与邻域一致并在 Props 注释说明）
4. **避免布尔陷阱**：单一布尔切换多种行为时改为 mode 枚举或拆组件
5. **禁止**：Props 传入可变对象并在子组件内就地改引用（影响所有引用方）

## 组件分层

| 层级 | 本项目对应 | 职责 | 允许依赖 |
|------|-----------|------|---------|
| 页面组件 | `views/*View.vue` | 路由页、业务编排、页面级状态 | components、stores、domain/*-api |
| 业务/复用组件 | `components/*` | 跨页 UI（Dialog、Overlay、Navigation） | stores、domain 纯逻辑（慎） |
| 根壳 | `App.vue` | 布局与 `<RouterView />` | 全局 stores（instance 等） |
| UI 库原子 | Element Plus `el-*` | 基础控件 | 无业务依赖 |

**通用组件禁止**直接调用 `*-api.ts` 或持有跨页业务真相；业务编排留在 View 或 store。

## 复用原则

- 跨页重复 ≥ 3 次再抽离；优先组合（props/slots）而非深继承
- 复用组件变更必须评估全部引用方（见 `docs/hooks/cr-checklist.md`）
- 现有高价值复用件：`SuggestionReviewDialog`（TargetedOptimization + Results）、`ResumeHistoryDialog`、`DestroyInstancePanel`、`InstanceLockOverlay`
- **禁止**：为单页一次性 UI 过早抽象；或修改共享 Dialog 却不跑相关 e2e 锚点

## 样式与 EP 边界

- 组件视觉优先走 `styles/` 设计令牌（`var(--*)`）与既有 BEM 类；新增 EP 覆盖写 `element-plus-apple.css`
- **保留** Element Plus DOM 结构与无障碍语义（e2e 依赖 `el-*` 结构）
- 响应式断点只加在 `overlays.css` 响应式区
