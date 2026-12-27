# 前端组件清单

- 扫描方式：两阶段（Phase 1 快速清单 + 评分 → Phase 2 分级产出）
- 框架：Vue 3（`<script setup>` + TypeScript），扫描范围 `frontend/src/`，共 21 个 `.vue` 文件
- 分级结果：深度展开 19（17 个 views + 2 个 dialog），摘要 1，索引 3
- 页面组件（`views/`）无 Props/Emits，作为路由入口直接深度展开；状态列为核心 `ref/computed` 摘选

---

## 一、页面组件（views/，深度展开）

### ResumeIntakeView — 简历录入

- **路径**：`frontend/src/views/ResumeIntakeView.vue`（993 行）
- **Props**：无（页面组件）
- **Emits**：无
- **子组件**：`ResumeHistoryDialog`
- **依赖模块**：`stores/resume`、`stores/resumeVersions`、`stores/jobTargets`、`domain/optimization-api`、`domain/resume-versions-api`、`domain/model-config-api`、`domain/results-api`
- **内部状态**（核心）：`draft`、`sourceFile`、`preview`、`previewOpen`、`hasResume`、`stale`、`markdownInput`、`pdfDocxInput`、`importDialogOpen/importBusy/importError/importFileName/importKeepSource/importVersionName`、`historyOpen`、`optimizationOpen/optimizationTask/optimizationPreview/optimizationCategory/optimizationStrength`、`polishOpen/polishTask/polishPreview/polishCategory/polishStrength`、`firstVersionOpen/firstVersionName/firstVersionAction`、`modelConfigs`、`selectedModelConfig`、`draftExportFormat`、`allowIdentityInfo`、`selectedEntry`、`targetPosition`、`confirmDialog`、`deleteImpact`
- **说明**：应用主入口页（`/`），承担简历来源录入（文件/PDF/DOCX/Markdown）、草稿编辑与预览、版本导入导出、全文润色与优化任务发起，并承载简历历史恢复对话框。

### CareerProfileView — 职业档案

- **路径**：`frontend/src/views/CareerProfileView.vue`（1615 行，仓库最大组件）
- **Props**：无
- **Emits**：无
- **子组件**：无（对话框以模板内联实现）
- **依赖模块**：`stores/careerProfile`、`stores/resumeVersions`、`domain/career-profile-api`、`domain/identity-api`、`domain/resume`
- **内部状态**（核心）：`form`、`editing`、`showCreate`、`verifiedEntries`、`manualAdditions`、`manualModule`、`manualText`、`groupedCandidates`、`searchQ`、`filterOpen/filterOrg/filterStatus/filterTags/filterTimeFrom/filterTimeTo/filterType`、`selectedIds`、`selectableOnly`、`batchMode/batchPreview/batchStatus/batchTags`、`generateMode/generateName/generateCompany/generatePosition/generateJd/generateOverrides/generatePreview/generateSubmitting/generateSelectedIds`、`historyDialogOpen/historyEntry/historyItems`、`deleteDialogOpen/deleteImpact/duplicateDialogOpen/duplicateHints`、`identityFields`、`statusMessage`、`errorMessage`
- **说明**：职业经历条目的全生命周期管理页：手动录入、批量筛选、AI 生成简历片段预览与提交、历史回看、删除/复制影响评估。

### InterviewPreparationView — 面试准备

- **路径**：`frontend/src/views/InterviewPreparationView.vue`（1074 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/interview-api`（任务/记录/历史/导出全家桶）、`domain/model-config-api`、`domain/career-profile-api`、`domain/identity-api`、`domain/templates-api`、`stores/resume`、`stores/resumeVersions`、`stores/jobTargets`
- **内部状态**（核心）：`records`、`activeRecord`、`selectedCategories`、`selectedEntryIds`、`selectedTemplateId`、`selectedConfig`、`task`、`status`、`previewOpen/preview/previewLoading/previewTargetId`、`finalPreviewText`、`retryPreview`、`visibleQuestions`、`questionCount`、`editQuestionOpen/editQuestionId/editForm`、`adviceDraft`、`historyOpen/historyEntries`、`exportOpen/exportFormat/exportIncludeMeta/exportSelectedIds`、`identityReport`、`identityFields`、`allowedIdentityIds`、`includeUnrecognized`、`serviceView`、`canStart`、`startHint`
- **说明**：面试题生成与管理页：按岗位/类目发起 AI 出题任务、题目编辑与建议、记录状态流转、历史版本恢复与导出。

### JobDocumentsView — 求职文档

- **路径**：`frontend/src/views/JobDocumentsView.vue`（941 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/job-documents-api`、`domain/model-config-api`、`domain/identity-api`、`domain/career-profile-api`、`domain/templates-api`、`stores/resume`、`stores/resumeVersions`、`stores/jobTargets`
- **内部状态**（核心）：`docType`、`channel`、`purpose`、`tone`、`emailSubject`、`salutation`、`showScenarioSalutation`、`selectedTarget`、`selectedEntryIds`、`selectedIdentityIds`、`selectedTemplateId`、`selectedConfig`、`task`、`status`、`open`、`detail`、`records`、`filteredRecords`、`history`、`previewOpen/preview/previewLoading`、`retryPreview`、`editTitle/editContent`、`exportFormat`、`includeResume`、`introDuration`、`userContext`、`identityFields`、`verifiedEntries`、`canPreview`、`startHint`、`error`
- **说明**：求职信/邮件等文档的生成管理页：多渠道文档任务发起、预览、编辑、标记（marker）、历史恢复与导出。

### AtsCheckView — ATS 检测

- **路径**：`frontend/src/views/AtsCheckView.vue`（509 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/ats-api`、`stores/resume`、`stores/resumeVersions`
- **内部状态**（核心）：`sourceMode`、`sourceLabel`、`retainedSource`、`tempFile`、`canDetect`、`detectHint`、`busy`、`status`、`records`、`selected`、`resultOpen`、`suggestionsOpen`、`applying`、`editingId`、`editText`、`pendingDelete`、`error`
- **说明**：简历 ATS 兼容性检测页：上传/引用简历来源、发起检测、查看建议列表并一键应用、记录删除。

### TemplatesView — 自定义模板

- **路径**：`frontend/src/views/TemplatesView.vue`（489 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/templates-api`
- **内部状态**（核心）：`templates`、`loading`、`form`、`editingId`、`dialog`、`newName`、`keywordsText`、`rulesText`、`fileInput`、`pendingFile`、`pendingTemplate/pendingWarnings/pendingConfirmAction/pendingId`、`conflictDiff/conflictMessage`、`exportPreview`、`status`、`error`
- **说明**：简历模板的增删改查页：表单编辑、文件导入、冲突 diff 提示、启用/禁用与导出。

### MatchingView — 岗位匹配

- **路径**：`frontend/src/views/MatchingView.vue`（431 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/matching-api`、`domain/model-config-api`、`domain/retry-snapshot`、`stores/resume`、`stores/resumeVersions`、`stores/jobTargets`
- **内部状态**（核心）：`selectedTarget`、`targetFilter`、`selectedConfig`、`configs`、`allowIdentityInfo`、`canStart`、`startHint`、`task`、`taskStatus`、`status`、`open`、`finalPreview`、`retryPreview`、`expectedOverall`、`overallIsValid`、`records`、`filteredRecords`、`error`
- **说明**：简历与目标岗位的匹配度分析页：选择岗位发起匹配任务、预览结果、查看历史记录列表。

### TargetedOptimizationView — 岗位定向优化

- **路径**：`frontend/src/views/TargetedOptimizationView.vue`（430 行）
- **Props**：无
- **Emits**：无
- **子组件**：`SuggestionReviewDialog`
- **依赖模块**：`domain/targeted-optimization-api`、`domain/model-config-api`、`domain/role-rules`、`domain/retry-snapshot`、`stores/resume`、`stores/resumeVersions`、`stores/jobTargets`、`stores/suggestions`
- **内部状态**（核心）：`selectedTarget`、`targetFilter`、`optimizationCategory`、`optimizationStrength`、`versionDefaultCategory`、`selectedConfig`、`configs`、`allowIdentityInfo`、`canStart`、`startHint`、`task`、`status`、`open`、`finalPreview`、`previewLoading`、`retryPreview`、`showSuggestionReview`、`records`、`filteredRecords`、`error`
- **说明**：针对目标岗位发起简历定向优化任务，预览优化差异并通过 `SuggestionReviewDialog` 审阅逐条建议。

### BackupRestoreView — 备份与恢复

- **路径**：`frontend/src/views/BackupRestoreView.vue`（411 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/backup-api`、`stores/instance`
- **内部状态**（核心）：`inventory`、`createPath`、`createPassphrase`、`createBusy`、`createConfirm`、`restorePath`、`restorePassphrase`、`restoreBusy`、`restoreResult`、`preview`、`previewBusy`、`preReplacePath`、`sourcePassword`、`status`、`error`
- **说明**：数据备份/恢复页：查看备份清单、创建加密备份、恢复前预览与确认执行。

### ResultsView — 结果记录

- **路径**：`frontend/src/views/ResultsView.vue`（404 行）
- **Props**：无
- **Emits**：无
- **子组件**：`SuggestionReviewDialog`
- **依赖模块**：`domain/results-api`、`domain/export-api`、`domain/resume-versions-api`、`stores/resumeVersions`、`stores/suggestions`
- **内部状态**（核心）：`records`、`visibleRecords`、`visibleCount`、`loading`、`selected`、`runningCount`、`reportSourceId`、`reportDiagnosisId`、`sourceKind`、`sourceId`、`sourceLabel`、`sourceContent`、`currentResume`、`currentVersionName`、`currentSourceUnavailable`、`eligibleFullSources`、`exportFormat`、`singleExportFormat`、`exportVersionName`、`formatOptions`、`showSuggestionReview`、`pendingDelete`、`error`
- **说明**：诊断/优化结果的汇总列表页：按来源查看记录、导出报告（DOCX/PDF 等）、删除记录、审阅优化建议。

### RiskCheckView — 风险检测

- **路径**：`frontend/src/views/RiskCheckView.vue`（360 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/risk-api`、`stores/resume`
- **内部状态**（核心）：`canDetect`、`detectHint`、`busy`、`status`、`records`、`selected`、`acting`、`pendingDelete`、`error`
- **说明**：简历风险项检测页：发起检测、查看风险发现（finding）列表、更新 finding 状态、删除记录。

### DiagnosisView — 全文诊断

- **路径**：`frontend/src/views/DiagnosisView.vue`（355 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/diagnosis-api`、`domain/model-config-api`、`domain/retry-snapshot`、`stores/resume`、`stores/resumeVersions`
- **内部状态**（核心）：`selectedConfig`、`configs`、`allowIdentityInfo`、`canStart`、`startHint`、`task`、`taskStatus`、`status`、`open`、`finalPreview`、`retryPreview`、`expectedOverall`、`overallIsValid`、`sortedIssues`、`records`、`recentRecords`、`error`
- **说明**：简历全文诊断页：发起诊断任务、预览诊断快照、按严重度排序问题列表、查看历史记录。

### IdentityView — 身份资料

- **路径**：`frontend/src/views/IdentityView.vue`（353 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/identity-api`
- **内部状态**（核心）：`fields`、`loading`、`form`、`dialog`、`editingId`、`pendingId`、`allowedIds`、`preview`、`previewLoading`、`previewError`、`status`、`error`
- **说明**：身份信息字段管理页：字段的增删改、发布预览（`previewIdentityRelease`）与敏感字段可见性控制。

### InstanceSettingsView — 实例设置

- **路径**：`frontend/src/views/InstanceSettingsView.vue`（301 行）
- **Props**：无
- **Emits**：无
- **子组件**：`DestroyInstancePanel`
- **依赖模块**：`domain/instance-api`、`stores/instance`
- **内部状态**（核心）：`initialized`、`locked`、`idleMinutes`、`setupPassword`、`setupConfirm`、`changeCurrent`、`changeNew`、`changeConfirm`、`busy`、`status`、`error`
- **说明**：实例级安全设置页：初始化/修改实例密码、空闲锁定时长配置、手动锁定，并嵌入销毁重置面板。

### ModelConfigsView — 模型配置

- **路径**：`frontend/src/views/ModelConfigsView.vue`（237 行）
- **Props**：无
- **Emits**：无
- **子组件**：无
- **依赖模块**：`domain/model-config-api`
- **内部状态**（核心）：`configs`、`loading`、`form`、`dialog`、`editingId`、`pendingId`、`selectedForDeletion`、`technicalDetail`、`showTechnicalDetail`、`status`、`error`
- **说明**：LLM 模型配置管理页：配置增删改、连通性测试、当前选用配置切换与 API Key 清除。

---

## 二、深度展开（非页面高分组件）

### SuggestionReviewDialog — 优化建议审阅对话框

- **路径**：`frontend/src/components/SuggestionReviewDialog.vue`（500 行，评分 8）
- **Props**：

  ```ts
  { modelValue: boolean }  // v-model 控制显隐
  ```

- **Emits**：

  ```ts
  { 'update:modelValue': [value: boolean] }
  ```

- **子组件**：无
- **依赖模块**：`stores/suggestions`、`stores/resume`、`domain/suggestion-diff`
- **内部状态**：`pending`、`selectedKeys`、`selectedSuggestions`、`unitGroups`、`mergeable`、`needsMerge`、`mergeOpen`、`mergeText`、`editingKey`、`editText`、`confirmingReject`、`batchAcceptDisabled`、`batchHint`、`showBatchPreview`、`blockedPending`、`draftBlocked`、`staleBlocked`、`writeBlocked`
- **说明**：优化建议的批量审阅对话框：支持逐条/批量接受、拒绝确认、冲突合并（diff 行内编辑），并对草稿过期/写入受阻的建议做拦截提示。被 `TargetedOptimizationView` 与 `ResultsView` 复用。

### ResumeHistoryDialog — 简历修改历史对话框

- **路径**：`frontend/src/components/ResumeHistoryDialog.vue`（158 行，评分 8）
- **Props**：

  ```ts
  {
    modelValue: boolean        // v-model 控制显隐
    restoreDisabled: boolean   // 恢复被阻止（过期/未保存草稿）时为 true，列表仍可查看
    restoreHint: string        // 恢复被阻止时的提示文案
  }
  ```

- **Emits**：

  ```ts
  { 'update:modelValue': [value: boolean] }
  ```

- **子组件**：无
- **依赖模块**：`stores/resumeHistory`
- **内部状态**：`confirmingRestore`
- **说明**：简历版本修改历史的查看与恢复对话框；恢复动作带确认，且在 `restoreDisabled` 下仅可浏览。

---

## 三、摘要（score 4–6 / 中等价值）

### DestroyInstancePanel — 销毁并重置面板

- **路径**：`frontend/src/components/DestroyInstancePanel.vue`（105 行，评分 5）
- **Emits**：`destroyed`
- **Props**：无
- **说明**：实例销毁/重置的确认面板：展开输入确认短语后调用 `destroyInstance`，成功后向父级发 `destroyed`。被 `InstanceSettingsView` 与 `InstanceLockOverlay` 复用。

---

## 四、索引（score ≤3）

| 组件 | 路径 | 行数 |
|------|------|------|
| AppNavigation | `frontend/src/components/AppNavigation.vue` | 910 |
| InstanceLockOverlay | `frontend/src/components/InstanceLockOverlay.vue` | 90 |
| App | `frontend/src/App.vue` | 30 |

<!-- TODO: 待确认：AppNavigation（910 行）虽无 props/emits 但状态极多（版本对比、目标管理、影响评估等内联对话框），如后续需要可升级为深度展开 -->
