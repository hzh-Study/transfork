# 前端路由配置

> 生成时间：2026-12-27
> 路由文件：`frontend/src/router.ts`
> 路由总数：15
> 框架：Vue 3 + Vue Router 4（`createRouter` + `createWebHistory`）
> 挂载入口：`frontend/src/main.ts`（`createApp(...).use(router)`）

## 路由表

| 路径 | 名称 | 组件 | 权限 | 懒加载 |
|------|------|------|------|--------|
| `/` | resume-intake | ResumeIntakeView.vue | - | ❌ 静态导入 |
| `/career-profile` | career-profile | CareerProfileView.vue | - | ❌ 静态导入 |
| `/identity` | identity-fields | IdentityView.vue | - | ❌ 静态导入 |
| `/diagnosis` | diagnosis | DiagnosisView.vue | - | ❌ 静态导入 |
| `/matching` | matching | MatchingView.vue | - | ❌ 静态导入 |
| `/targeted-optimization` | targeted-optimization | TargetedOptimizationView.vue | - | ❌ 静态导入 |
| `/interview` | interview-preparation | InterviewPreparationView.vue | - | ❌ 静态导入 |
| `/job-documents` | job-documents | JobDocumentsView.vue | - | ❌ 静态导入 |
| `/ats` | ats-check | AtsCheckView.vue | - | ❌ 静态导入 |
| `/risk` | risk-check | RiskCheckView.vue | - | ❌ 静态导入 |
| `/settings/models` | model-configs | ModelConfigsView.vue | - | ❌ 静态导入 |
| `/settings/templates` | templates | TemplatesView.vue | - | ❌ 静态导入 |
| `/settings/instance` | instance-settings | InstanceSettingsView.vue | - | ❌ 静态导入 |
| `/settings/backup` | backup-restore | BackupRestoreView.vue | - | ❌ 静态导入 |
| `/results` | results | ResultsView.vue | - | ❌ 静态导入 |

## 嵌套路由

无 `children` 嵌套。路由表为完全扁平结构；`/settings/*` 仅为路径前缀分组，非父子路由关系。

```
/（根，无 children）
├── /career-profile
├── /identity
├── /diagnosis
├── /matching
├── /targeted-optimization
├── /interview
├── /job-documents
├── /ats
├── /risk
├── /settings/models
├── /settings/templates
├── /settings/instance
├── /settings/backup
└── /results
```

## 路由守卫

- `beforeEach`：无（未在 `frontend/src` 检测到 `router.beforeEach`）
- `beforeResolve`：无
- `afterEach`：无
- 其他全局守卫：无

导航拦截相关逻辑（如有）不在路由层实现；本扫描未展开组件/状态层。

## 权限配置模式

- 鉴权方式：无路由层鉴权（无 `meta.requireAuth` / `meta.roles` / token 守卫）
- 公开路由：全部 15 条均无权限标记
- 私有路由：无
- 动态路由：无（无 `:param`、无 `router.addRoute`）
- 通配符 / 404：无（无 `*`、`:pathMatch(.*)*`）
- 重定向：无（无 `redirect` 配置）

## 路由元信息摘要

| 指标 | 值 |
|------|-----|
| 总路由数 | 15 |
| 嵌套最深层级 | 1（全部顶层） |
| 动态参数路由 | 0 |
| 通配符路由 | 0 |
| 重定向路由 | 0 |
| 全局守卫 | 0 |
| 懒加载覆盖率 | 0%（0/15，全部静态 import） |
| history 模式 | `createWebHistory()`（HTML5 History，非 hash） |

## 说明

- 组件均在文件顶部静态 `import`，无 `() => import(...)` 懒加载。
- 导航 UI：`frontend/src/components/AppNavigation.vue` 使用 `RouterLink` / `useRouter` / `useRoute`。
- 根视图挂载：`frontend/src/App.vue` 中 `<RouterView />`。
