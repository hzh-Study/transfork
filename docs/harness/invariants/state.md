# 状态管理规约

> 来源：`docs/knowledge/state.md` 实际 Pinia 清单 + 模板基线。
> 方案：**Pinia ^3.0.4**，`frontend/src/stores/` 共 **7** 个 store；无 Vuex/持久化插件。

## 状态分层

### 1. 局部状态（View / Component 内）— **优先**
- 表单 draft、dialog open、loading、临时筛选 UI
- 页面独有数据未提升前不进 store
- 例：`ResumeIntakeView` 的 import 对话框字段、各 View 的 `error`/`status` 展示态

### 2. 共享状态（Pinia store）— 谨慎
- 跨页业务数据：当前简历、版本列表、岗位目标、建议列表、实例锁状态等
- 本项目 store 边界（勿合并成巨型 store）：

| Store | 职责摘要 |
|-------|---------|
| `useResumeStore` | 当前简历加载/保存/防抖队列/过期标记 |
| `useResumeVersionsStore` | 版本列表与选中、删除影响 |
| `useHistoryStore` | 修改历史与恢复 |
| `useSuggestionsStore` | 优化建议列表与应用 |
| `useCareerProfileStore` | 职业档案条目与候选 |
| `useJobTargetsStore` | 岗位目标 + localStorage 选择持久化 |
| `useInstanceStore` | 实例状态/锁定（options 风格） |

### 3. URL / 路由状态
- 路由为扁平 15 条、无守卫、无动态段（见 `routes.md`）
- 分页/筛选若需可分享，优先 query（现状多为组件内 state——新需求再引入，不强制回填）

## 状态设计原则

1. **单一数据源**：同一业务真相只在一处 store/服务端
2. **可推导不存储**：computed 优先（如 `selectedTarget`、`selected`）
3. **不可变更新**：返回新引用，不直接 mutate 数组/对象共享引用
4. **跨 store 调用克制**：允许白名单（见下），禁止网状互调

## 跨 Store 关系（白名单，来自扫描）

- `useHistoryStore.restore` → `useResumeStore.load`
- `useResumeVersionsStore.select/create/...` → `useResumeStore`（select 前 `flushStructuredSave`）
- `useSuggestionsStore.apply` → `useResumeStore.load` + 自身刷新
- 其余 store 互不引用；`jobTargets` 与 `resume` 仅经 `loadedVersionId` 间接关联

**新增跨 store 调用须写入本文件或 `docs/knowledge/state.md`，禁止静默耦合。**

## Store 设计规范

- 每个 store 职责边界清晰；业务副作用（fetch）调用 `domain/*-api.ts`，不在 store 里裸 `fetch`
- store 内不放纯 UI 开关（除非多页共享，如 instance lock）
- 持久化：默认无；`jobTargets` 手写 localStorage key `offresume_job_target_selection`——新增持久化须显式命名与迁移说明
- 保存竞态：简历结构化保存队列/代际在 `resume.ts` 模块私有字段——改动须保持防竞态语义并更新测试/e2e
- **禁止**：引入第二套全局状态库而未改 ADR/架构文档；绕过 store 在多个 View 各拉一份同一接口数据而不标缓存策略
