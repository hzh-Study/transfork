# 前端状态管理

> 生成时间：2026-12-27
> 状态管理方案：Pinia ^3.0.4（`frontend/src/main.ts` 中 `createApp(...).use(createPinia())`）
> Store 总数：7

全部 store 位于 `frontend/src/stores/`，除 `useInstanceStore` 采用 options 风格外，其余均为 setup 风格（`ref` + 函数返回）。无 Vuex / Redux / Zustand 等其他方案，无独立持久化插件（`pinia-plugin-persistedstate` 未安装），仅 `jobTargets` 手写 localStorage。

## Store 清单

| Store 名称 | 路径 | State 字段数 | Actions | 持久化 |
|------------|------|-------------|---------|--------|
| useCareerProfileStore | frontend/src/stores/careerProfile.ts | 7 | 14 | 无 |
| useInstanceStore | frontend/src/stores/instance.ts | 2 | 1 | 无 |
| useJobTargetsStore | frontend/src/stores/jobTargets.ts | 6（+1 computed） | 6 | ✅ localStorage |
| useResumeStore | frontend/src/stores/resume.ts | 9 | 11（+1 getter） | 无（数据在服务端） |
| useHistoryStore | frontend/src/stores/resumeHistory.ts | 6 | 5 | 无 |
| useResumeVersionsStore | frontend/src/stores/resumeVersions.ts | 6（+1 computed） | 9 | 无（选中版本在服务端） |
| useSuggestionsStore | frontend/src/stores/suggestions.ts | 7 | 3 | 无 |

## 详细说明

### useCareerProfileStore
- **路径**：`frontend/src/stores/careerProfile.ts`（id: `careerProfile`）
- **State**：`{ entries, loading, error, filters, candidates, extractLoading, extractResumeName }`
- **Actions**：`load`, `loadCandidates`, `extract`, `patchCandidate`, `confirmCandidate`, `discardCandidate`, `create`, `update`, `setStatus`, `history`, `restore`, `fetchDeleteImpact`, `remove`, `batch`
- **持久化**：无；依赖 `../domain/career-profile-api`

### useInstanceStore
- **路径**：`frontend/src/stores/instance.ts`（id: `instance`，options 风格）
- **State**：`{ status: InstanceStatus | null, refreshError }`
- **Actions**：`refresh`（App 层定期刷新；锁定遮罩与实例设置页读取）
- **持久化**：无；依赖 `../domain/instance-api`

### useJobTargetsStore
- **路径**：`frontend/src/stores/jobTargets.ts`（id: `jobTargets`）
- **State**：`{ targets, loadedVersionId, loading, error, saveStatus, selectedTargetId }`，computed：`selectedTarget`
- **Actions**：`load`, `create`, `update`, `select`, `fetchDeletionImpact`, `remove`
- **持久化**：✅ localStorage，key 为 `offresume_job_target_selection`（按简历版本分键的选择映射 `Record<versionId, targetId>`，手写 `readSelectionMap`/`writeSelectionMap`，非 Pinia 插件）
- **内部辅助**（非导出 action）：`persistSelection`, `restoreSelection`

### useResumeStore
- **路径**：`frontend/src/stores/resume.ts`（id: `resume`）
- **State**：`{ resume, loading, saving, error, parseFailed, isStale, saveStatus, contentRevision, draftIsChanged }`；getter：`structuredSaveGeneration`
- **Actions**：`load`, `save`, `retry`, `saveSections`, `saveSectionsForGeneration`, `queueStructuredSave`, `invalidatePendingStructuredSave`, `flushStructuredSave`, `previewReparse`, `confirmReparse`, `markStale`
- **持久化**：无（结构化内容存服务端）；模块内有非响应式私有字段用于保存队列/代际防竞态（`saveQueue`、`pendingStructuredSave`、`queuedSections` 等，不在 state 中）
- **职责**：当前简历的加载、原始文本/结构化内容保存（250ms 防抖队列）、重新解析预览与确认

### useHistoryStore
- **路径**：`frontend/src/stores/resumeHistory.ts`（id: `resumeHistory`，导出名 `useHistoryStore`）
- **State**：`{ entries, loading, restoring, error, success, detail }`
- **Actions**：`load`, `inspect`, `backToList`, `restore`, `clearMessages`
- **持久化**：无；`restore` 成功后会调用 `useResumeStore().load()` 重载简历

### useResumeVersionsStore
- **路径**：`frontend/src/stores/resumeVersions.ts`（id: `resumeVersions`）
- **State**：`{ versions, selectedId, loading, error, metaSaveStatus, runningTasks }`，computed：`selected`
- **Actions**：`load`, `refreshRunningTasks`, `select`, `create`, `duplicate`, `updateMetadata`, `fetchDeletionImpact`, `fetchCompare`, `remove`
- **持久化**：无（`selected_id` 由服务端 `listResumeVersions` 返回）

### useSuggestionsStore
- **路径**：`frontend/src/stores/suggestions.ts`（id: `suggestions`）
- **State**：`{ suggestions, versionName, counts, loading, applying, error, success }`
- **Actions**：`load`, `apply`, `clearMessages`
- **持久化**：无；`apply` 成功后并行刷新自身与 `useResumeStore`

## 跨 Store 关系

- `useHistoryStore.restore` → 调用 `useResumeStore`（`flush`/`load` 重载当前简历）
- `useResumeVersionsStore.select/create/duplicate/remove` → 调用 `useResumeStore.load()`（切版本后重载简历；`select` 前先 `flushStructuredSave`）
- `useSuggestionsStore.apply` → 调用 `useResumeStore.load()`（写入后刷新简历）
- 其余 store（careerProfile、instance、jobTargets、jobTargets 与 resume 仅通过 `loadedVersionId` 间接关联）互不引用

## 主要消费方（粗粒度）

- `App.vue` / `AppNavigation.vue` / `InstanceLockOverlay.vue` / `InstanceSettingsView.vue` / `DestroyInstancePanel.vue` → `useInstanceStore`
- `ResumeIntakeView.vue`、`BackupRestoreView.vue`、`DiagnosisView.vue`、`JobDocumentsView.vue`、`MatchingView.vue`、`ResultsView.vue`、`AtsCheckView.vue`、`RiskCheckView.vue`、`TargetedOptimizationView.vue`、`InterviewPreparationView.vue` 等视图 → `useResumeStore` / `useResumeVersionsStore` 等 <!-- TODO: 视图与 store 的逐条映射为 grep 粗匹配，未逐一核验 -->
- `CareerProfileView.vue` → `useCareerProfileStore`
- `ResumeHistoryDialog.vue` → `useHistoryStore`
- `SuggestionReviewDialog.vue` → `useSuggestionsStore`
