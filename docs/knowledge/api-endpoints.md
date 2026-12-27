# 前端 API 调用清单

> 生成时间：2026-12-27
> 封装基础：原生 `fetch`（无 axios / 无统一 request 封装；各模块自带 `apiBase` 声明与响应解析 helper）
> 端点总数：165（唯一方法+路径；调用点 168 处。方法分布：POST 84、GET 51、DELETE 16、PUT 14、PATCH 3）

## 封装层

项目没有集中式 HTTP client。所有请求都写在 `frontend/src/domain/*-api.ts` 中，模式统一：

- 基础地址：`const apiBase = import.meta.env.VITE_API_BASE_URL ?? "/api"`（每个文件各自声明一次）
- 请求：原生 `fetch(`${apiBase}/...`)`；POST/PUT/PATCH 手动带 `Content-Type: application/json` 与 `JSON.stringify` body；`templates-api` 的导入走 `FormData`（浏览器自动设 multipart boundary）
- 响应：各文件私有的 `async function json<T>(response: Response, fallback?)` helper——非 2xx 时读取 FastAPI 风格 `detail` 抛 `Error`，中文文案内联在各文件
- 少数模块有局部封装函数（仍基于同一 fetch 模式）：`backup-api.ts` 的 `post()`、`instance-api.ts` 的 `post()`、`templates-api.ts` 的 `request<T>()`；`backup-api.ts` / `instance-api.ts` / `templates-api.ts` 使用结构化错误类（`BackupApiError.code`、`InstanceApiError.retry_after_seconds`、`TemplateApiError`）

| 文件 | 职责 | 端点数 |
|------|------|--------|
| frontend/src/domain/ats-api.ts | ATS 记录（`/ats`, `/exports`, `/resume-versions`） | 8 |
| frontend/src/domain/backup-api.ts | 备份（`/backup`） | 4 |
| frontend/src/domain/career-profile-api.ts | 职业画像（`/career-profile`） | 20 |
| frontend/src/domain/diagnosis-api.ts | 诊断（`/diagnosis-preview`, `/diagnosis-records`, `/diagnosis-tasks`, `/resume`） | 8 |
| frontend/src/domain/export-api.ts | 导出（`/exports`） | 2 |
| frontend/src/domain/identity-api.ts | 身份资料（`/identity-fields`） | 5 |
| frontend/src/domain/instance-api.ts | 实例/锁（`/instance`） | 8 |
| frontend/src/domain/interview-api.ts | 面试记录（`/exports`, `/interview-preview`, `/interview-records`, `/interview-tasks`） | 18 |
| frontend/src/domain/job-documents-api.ts | 求职文档（`/exports`, `/job-documents`） | 14 |
| frontend/src/domain/job-targets-api.ts | 求职目标（`/job-targets`, `/resume-versions`） | 5 |
| frontend/src/domain/matching-api.ts | 匹配（`/matching-preview`, `/matching-records`, `/matching-tasks`） | 8 |
| frontend/src/domain/model-config-api.ts | 模型配置（`/model-configs`） | 8 |
| frontend/src/domain/optimization-api.ts | 优化（`/optimization-tasks`, `/resume-polish-preview`, `/resume-polish-tasks`） | 7 |
| frontend/src/domain/results-api.ts | 结果/诊断记录（`/clear-all`, `/diagnosis-records`, `/optimization-records`, `/results`, `/resume`） | 8 |
| frontend/src/domain/resume-api.ts | 简历（`/resume`） | 7 |
| frontend/src/domain/resume-history-api.ts | 简历编辑历史（`/resume`） | 3 |
| frontend/src/domain/resume-versions-api.ts | 简历版本（`/resume-versions`, `/running-tasks`） | 12 |
| frontend/src/domain/risk-api.ts | 风险（`/risk`） | 5 |
| frontend/src/domain/suggestions-api.ts | 建议（`/suggestions`） | 2 |
| frontend/src/domain/targeted-optimization-api.ts | 定向优化（`/targeted-optimization-preview`, `/targeted-optimization-records`, `/targeted-optimization-tasks`） | 8 |
| frontend/src/domain/templates-api.ts | 模板（`/templates`） | 8 |

## 拦截器

**无全局请求/响应拦截器**（项目不使用 axios，没有 interceptor 概念）。横切行为如下：

### 请求侧
- 无 Authorization / token 注入（全仓库无 `Authorization`/`Bearer` 头）
- 无签名、无 `X-Request-Id`；未设置 credentials（沿用 fetch 默认）
- JSON 请求由各调用点手动设置 `Content-Type: application/json`

### 响应侧
- 统一模式：`response.ok` 检查 → 解析 `body.detail`（FastAPI 错误格式）→ `throw new Error(...)`，错误文案为各文件内中文 fallback
- `backup-api.ts` / `instance-api.ts` / `templates-api.ts` 使用结构化错误类（含错误码与附加字段）
- 无统一业务码、无全局 toast、无 401 跳转登录

### 超时与取消
- 无超时配置，无 `AbortController` / `signal` / CancelToken；轮询与重试由调用方（store / `domain/stall-retry.ts`）自行管理

## 端点清单

共 165 个唯一端点（方法+路径），按模块（文件）分组。`调用方` 为封装该请求的导出函数名及其调用所在行号（`函数名:行号`）。

### 概要（按模块）

| 模块 | 文件 | 方法分布 | 端点数 | 调用点 |
|------|------|----------|--------|--------|
| ATS 记录 | `ats-api.ts` | POST 4 / GET 3 / DELETE 1 | 8 | 8 |
| 备份 | `backup-api.ts` | POST 3 / GET 1 | 4 | 4 |
| 职业画像 | `career-profile-api.ts` | POST 11 / GET 6 / PUT 1 / DELETE 1 / PATCH 1 | 20 | 20 |
| 诊断 | `diagnosis-api.ts` | POST 5 / GET 3 | 8 | 8 |
| 导出 | `export-api.ts` | POST 2 | 2 | 2 |
| 身份资料 | `identity-api.ts` | POST 2 / GET 1 / PUT 1 / DELETE 1 | 5 | 5 |
| 实例/锁 | `instance-api.ts` | POST 4 / GET 2 / PUT 2 | 8 | 8 |
| 面试记录 | `interview-api.ts` | POST 12 / GET 4 / PATCH 1 / DELETE 1 | 18 | 18 |
| 求职文档 | `job-documents-api.ts` | POST 8 / GET 3 / PUT 2 / DELETE 1 | 14 | 14 |
| 求职目标 | `job-targets-api.ts` | GET 2 / POST 1 / PUT 1 / DELETE 1 | 5 | 5 |
| 匹配 | `matching-api.ts` | POST 5 / GET 3 | 8 | 8 |
| 模型配置 | `model-config-api.ts` | POST 4 / DELETE 2 / GET 1 / PUT 1 | 8 | 8 |
| 优化 | `optimization-api.ts` | POST 6 / GET 1 | 7 | 7 |
| 结果/诊断记录 | `results-api.ts` | GET 4 / DELETE 4 | 8 | 8 |
| 简历 | `resume-api.ts` | PUT 4 / POST 2 / GET 1 | 7 | 7 |
| 简历编辑历史 | `resume-history-api.ts` | GET 2 / POST 1 | 3 | 3 |
| 简历版本 | `resume-versions-api.ts` | GET 5 / POST 4 / DELETE 2 / PUT 1 | 12 | 12 |
| 风险 | `risk-api.ts` | GET 2 / POST 1 / PATCH 1 / DELETE 1 | 5 | 5 |
| 建议 | `suggestions-api.ts` | GET 1 / POST 1 | 2 | 2 |
| 定向优化 | `targeted-optimization-api.ts` | POST 5 / GET 3 | 8 | 8 |
| 模板 | `templates-api.ts` | GET 3 / POST 3 / PUT 1 / DELETE 1 | 8 | 8 |

### 高频/多处引用端点

| 方法 | 路径 | 引用数 | 引用位置 |
|------|------|--------|----------|
| GET | `/resume/current` | 3 | getCurrentResumeSnapshot (diagnosis-api.ts:88); getCurrentResumeForExport (results-api.ts:26); getCurrentResume (resume-api.ts:6) |
| GET | `/resume-versions/${versionId}/source-file` | 2 | fetchRetainedSourceFile (ats-api.ts:149); getSourceFileInfo (resume-versions-api.ts:188) |

### 详细清单（按模块）

#### ATS 记录 `ats-api.ts`（前缀 `/ats`, `/exports`, `/resume-versions`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/ats/checks` | createAtsCheck:126 | `source: AtsCheckSource = 'auto'` | `Promise<AtsRecord>` |
| POST | `/ats/checks/temp-file` | createAtsCheckTempFile:140 | `file: File` | `Promise<AtsRecord>` |
| GET | `/ats/records` | listAtsRecords:161 | `-` | `Promise<{ records: AtsRecord[] resume_id: number \| null resume_name: string \| null }>` |
| DELETE | `/ats/records/${recordId}` | deleteAtsRecord:173 | `recordId: string` | `Promise<void>` |
| GET | `/ats/records/${recordId}` | getAtsRecord:166 | `recordId: string` | `Promise<AtsRecord>` |
| POST | `/ats/suggestions/apply` | applyAtsActions:179 | `actions: AtsApplyAction[]` | `Promise<AtsApplyResult>` |
| POST | `/exports/ats-record` | fetchAtsRecordPdf:189 | `recordId: string` | `Promise<Blob>` |
| GET | `/resume-versions/${versionId}/source-file` | fetchRetainedSourceFile:149 | `versionId: number,` | `Promise<{ filename: string; size: number } \| null>` |

#### 备份 `backup-api.ts`（前缀 `/backup`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/backup/create` | createBackup:101 | `path: string, passphrase: string, confirmation: string,` | `Promise<BackupCreateResult>` |
| GET | `/backup/inventory` | getBackupInventory:93 | `-` | `Promise<BackupInventory>` |
| POST | `/backup/preview` | previewBackup:105 | `path: string, passphrase: string` | `Promise<BackupPreview>` |
| POST | `/backup/restore` | restoreBackup:119 | `path: string, passphrase: string, options: RestoreOptions = {},` | `Promise<BackupRestoreResult>` |

#### 职业画像 `career-profile-api.ts`（前缀 `/career-profile`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| GET | `/career-profile/candidates` | listCareerCandidates:307 | `-` | `Promise<CareerCandidate[]>` |
| PATCH | `/career-profile/candidates/${candidateId}` | updateCareerCandidate:316 | `candidateId: number, payload: CareerCandidatePatch,` | `Promise<CareerCandidate>` |
| POST | `/career-profile/candidates/${candidateId}/confirm` | confirmCareerCandidate:329 | `candidateId: number,` | `Promise<{ candidate: CareerCandidate; entry: CareerEntry }>` |
| POST | `/career-profile/candidates/${candidateId}/discard` | discardCareerCandidate:337 | `candidateId: number` | `Promise<CareerCandidate>` |
| POST | `/career-profile/entries` | createCareerEntry:150 | `payload: CareerEntryPayload,` | `Promise<{ entry: CareerEntry; duplicate_hints: CareerEntryDuplicateHint[] }>` |
| GET | `/career-profile/entries${query}` | listCareerEntries:123 | `filters: CareerEntryFilters = {}` | `Promise<CareerEntry[]>` |
| DELETE | `/career-profile/entries/${entryId}` | deleteCareerEntry:227 | `entryId: number` | `Promise<{ deleted: boolean; marked_references: number }>` |
| GET | `/career-profile/entries/${entryId}` | getCareerEntry:129 | `entryId: number` | `Promise<CareerEntry>` |
| PUT | `/career-profile/entries/${entryId}` | updateCareerEntry:163 | `entryId: number, payload: CareerEntryPayload,` | `Promise<{ entry: CareerEntry; changed: string[]; marked_references: number }>` |
| GET | `/career-profile/entries/${entryId}/delete-impact` | getCareerEntryDeleteImpact:223 | `entryId: number` | `Promise<CareerEntryDeleteImpact>` |
| GET | `/career-profile/entries/${entryId}/history` | listCareerEntryHistory:186 | `entryId: number` | `Promise<CareerEntryHistoryItem[]>` |
| GET | `/career-profile/entries/${entryId}/history/${historyId}` | getCareerEntryHistory:196 | `entryId: number, historyId: number,` | `Promise<CareerEntryHistoryItem & { state: Record<string, unknown> }>` |
| POST | `/career-profile/entries/${entryId}/history/${historyId}/restore` | restoreCareerEntryHistory:203 | `entryId: number, historyId: number` | `Promise<CareerEntry>` |
| POST | `/career-profile/entries/${entryId}/merge` | mergeCareerEntry:235 | `entryId: number, payload: { other_id: number; content?: Record<string, 'target' \| 'other'>; sources?: 'target' \| 'other' \| 'both' },` | `Promise<{ entry: CareerEntry; merged_id: number }>` |
| POST | `/career-profile/entries/${entryId}/sources` | addCareerEntrySource:213 | `entryId: number, payload: { resume_id: number; note?: string \| null },` | `Promise<CareerEntry>` |
| POST | `/career-profile/entries/${entryId}/status` | setCareerEntryStatus:176 | `entryId: number, status: CareerEntryStatus,` | `Promise<{ entry: CareerEntry; changed: boolean }>` |
| POST | `/career-profile/entries/batch` | batchCareerEntries:251 | `payload: { action: 'status' \| 'add_tags' \| 'remove_tags' \| 'delete' ids: number[] status?: CareerEntryStatus tags?: string[] confirm?: boolean }` | `Promise<CareerBatchResult>` |
| POST | `/career-profile/extract` | extractCareerCandidates:303 | `-` | `Promise<CareerExtractResult>` |
| POST | `/career-profile/generate` | generateResumeFromProfile:398 | `payload: ProfileGeneratePayload & { name: string },` | `Promise<ProfileGenerateResult>` |
| POST | `/career-profile/generate/preview` | previewProfileGenerate:386 | `payload: ProfileGeneratePayload` | `Promise<ProfileGeneratePreview>` |

#### 诊断 `diagnosis-api.ts`（前缀 `/diagnosis-preview`, `/diagnosis-records`, `/diagnosis-tasks`, `/resume`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/diagnosis-preview` | previewDiagnosis:76 | `input: DiagnosisInput` | `Promise<{ input_snapshot: DiagnosisInputSnapshot; service: string; config_revision: number; raw_revision: number; structure_revision: number }>` |
| GET | `/diagnosis-records` | listDiagnosisRecords:114 | `-` | `Promise<DiagnosisRecord[]>` |
| POST | `/diagnosis-tasks` | createDiagnosisTask:72 | `input: DiagnosisInput` | `Promise<DiagnosisTask>` |
| GET | `/diagnosis-tasks/${encodeURIComponent(taskId)}` | getDiagnosisTask:84 | `taskId: string` | `Promise<DiagnosisTask>` |
| POST | `/diagnosis-tasks/${encodeURIComponent(taskId)}/cancel` | cancelDiagnosisTask:110 | `taskId: string` | `Promise<DiagnosisTask>` |
| POST | `/diagnosis-tasks/${encodeURIComponent(taskId)}/retry` | retryDiagnosisTask:80 | `taskId: string` | `Promise<DiagnosisTask>` |
| POST | `/diagnosis-tasks/${encodeURIComponent(taskId)}/start` | startDiagnosisTask:102 | `taskId: string` | `Promise<DiagnosisTask>` |
| GET | `/resume/current` | getCurrentResumeSnapshot:88 | `-` | `Promise<{ resume: DiagnosisPreviewResume \| null }>` |

#### 导出 `export-api.ts`（前缀 `/exports`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/exports/optimization-report` | fetchOptimizationReport:29 | `payload: { record_id: string diagnosis_record_id?: string }` | `Promise<Blob>` |
| POST | `/exports/resume-document` | fetchResumeDocument:12 | `payload: { format: ServerExportFormat source: ExportSource record_id?: string }` | `Promise<Blob>` |

#### 身份资料 `identity-api.ts`（前缀 `/identity-fields`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| GET | `/identity-fields` | listIdentityFields:47 | `-` | `Promise<IdentityField[]>` |
| POST | `/identity-fields` | createIdentityField:57 | `payload: { kind: IdentityField['kind'] value: string label?: string }` | `Promise<IdentityField>` |
| DELETE | `/identity-fields/${fieldId}` | deleteIdentityField:82 | `fieldId: number` | `Promise<void>` |
| PUT | `/identity-fields/${fieldId}` | updateIdentityField:71 | `fieldId: number, payload: { value?: string; label?: string },` | `Promise<IdentityField>` |
| POST | `/identity-fields/preview` | previewIdentityRelease:89 | `allowedIds: number[]` | `Promise<IdentityPreview>` |

#### 实例/锁 `instance-api.ts`（前缀 `/instance`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/instance/destroy` | destroyInstance:98 | `confirmation: string` | `Promise<{ destroyed: boolean }>` |
| POST | `/instance/lock` | lockInstance:66 | `-` | `Promise<{ locked: boolean; cancelled_running_tasks: number }>` |
| POST | `/instance/password` | setupInstancePassword:58 | `password: string, confirmation: string` | `Promise<InstanceStatus>` |
| PUT | `/instance/password` | changeInstancePassword:75 | `currentPassword: string, newPassword: string, confirmation: string,` | `Promise<{ changed: boolean }>` |
| GET | `/instance/settings` | getInstanceSettings:84 | `-` | `Promise<InstanceSettings>` |
| PUT | `/instance/settings` | updateInstanceSettings:89 | `idleTimeoutMinutes: number` | `Promise<InstanceSettings>` |
| GET | `/instance/status` | getInstanceStatus:54 | `-` | `Promise<InstanceStatus>` |
| POST | `/instance/unlock` | unlockInstance:62 | `password: string` | `Promise<{ locked: boolean }>` |

#### 面试记录 `interview-api.ts`（前缀 `/exports`, `/interview-preview`, `/interview-records`, `/interview-tasks`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/exports/interview-handbook` | fetchInterviewHandbookExport:394 | `payload: { record_id: string format: 'txt' \| 'md' \| 'pdf' \| 'docx' question_ids?: number[] include_source_meta?: boolean }` | `Promise<Blob>` |
| POST | `/interview-preview` | previewInterview:223 | `input: InterviewInput` | `Promise<InterviewPreview>` |
| GET | `/interview-records` | listInterviewRecords:275 | `-` | `Promise<InterviewRecord[]>` |
| DELETE | `/interview-records/${encodeURIComponent(recordId)}` | deleteInterviewRecord:304 | `recordId: string` | `Promise<void>` |
| GET | `/interview-records/${encodeURIComponent(recordId)}` | getInterviewRecord:281 | `recordId: string` | `Promise<InterviewRecord>` |
| PATCH | `/interview-records/${encodeURIComponent(recordId)}` | updateInterviewRecordStatus:292 | `recordId: string, status: InterviewRecord['status'],` | `Promise<InterviewRecord>` |
| POST | `/interview-records/${encodeURIComponent(recordId)}/advice` | editInterviewAdvice:379 | `recordId: string, advice: string` | `Promise<{ advice_current: string }>` |
| GET | `/interview-records/${encodeURIComponent(recordId)}/history` | listInterviewRecordHistory:362 | `recordId: string` | `Promise<InterviewHistoryEntry[]>` |
| POST | `/interview-records/${encodeURIComponent(recordId)}/history/${historyId}/restore` | restoreInterviewRecordHistory:370 | `recordId: string, historyId: number` | `Promise<void>` |
| POST | `/interview-records/${encodeURIComponent(recordId)}/questions/${questionId}/delete` | deleteInterviewQuestion:339 | `recordId: string, questionId: number` | `Promise<{ question: InterviewQuestion }>` |
| POST | `/interview-records/${encodeURIComponent(recordId)}/questions/${questionId}/edit` | editInterviewQuestion:328 | `recordId: string, questionId: number, payload: { question?: string; star_points?: string[]; reference_answer?: string },` | `Promise<{ question: InterviewQuestion }>` |
| POST | `/interview-records/${encodeURIComponent(recordId)}/questions/${questionId}/regenerate` | regenerateInterviewQuestion:314 | `recordId: string, questionId: number,` | `Promise<InterviewTask>` |
| POST | `/interview-records/${encodeURIComponent(recordId)}/questions/${questionId}/versions/${versionId}/select` | selectInterviewQuestionVersion:352 | `recordId: string, questionId: number, versionId: number,` | `Promise<{ question: InterviewQuestion }>` |
| POST | `/interview-tasks` | createInterviewTask:234 | `input: InterviewInput` | `Promise<InterviewTask>` |
| GET | `/interview-tasks/${encodeURIComponent(taskId)}` | getInterviewTask:251 | `taskId: string` | `Promise<InterviewTask>` |
| POST | `/interview-tasks/${encodeURIComponent(taskId)}/cancel` | cancelInterviewTask:260 | `taskId: string` | `Promise<{ task_id: string; status: string }>` |
| POST | `/interview-tasks/${encodeURIComponent(taskId)}/retry` | retryInterviewTask:269 | `taskId: string,` | `Promise<InterviewTask & { retried_from?: string; preview?: TaskPreviewView }>` |
| POST | `/interview-tasks/${encodeURIComponent(taskId)}/start` | startInterviewTask:245 | `taskId: string` | `Promise<{ task_id: string; status: string }>` |

#### 求职文档 `job-documents-api.ts`（前缀 `/exports`, `/job-documents`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/exports/job-document` | fetchJobDocumentExport:283 | `payload: { record_id: string format: JobDocumentExportFormat }` | `Promise<Blob>` |
| GET | `/job-documents${query}` | listJobDocuments:205 | `filter?: { doc_type?: JobDocType; job_target_id?: number }` | `Promise<JobDocumentListItem[]>` |
| DELETE | `/job-documents/${encodeURIComponent(documentId)}` | deleteJobDocument:271 | `documentId: string` | `Promise<{ deleted: boolean }>` |
| GET | `/job-documents/${encodeURIComponent(documentId)}` | getJobDocument:215 | `documentId: string,` | `Promise<{ record: JobDocumentRecord; history: JobDocumentHistoryEntry[] }>` |
| PUT | `/job-documents/${encodeURIComponent(documentId)}` | updateJobDocument:225 | `documentId: string, payload: { content?: string; title?: string; purpose?: string \| null },` | `Promise<{ record: JobDocumentRecord; history: JobDocumentHistoryEntry[] }>` |
| POST | `/job-documents/${encodeURIComponent(documentId)}/duplicate` | duplicateJobDocument:249 | `documentId: string` | `Promise<{ record: JobDocumentRecord }>` |
| POST | `/job-documents/${encodeURIComponent(documentId)}/history/${historyId}/restore` | restoreJobDocumentHistory:239 | `documentId: string, historyId: number,` | `Promise<{ record: JobDocumentRecord; history: JobDocumentHistoryEntry[] }>` |
| PUT | `/job-documents/${encodeURIComponent(documentId)}/markers/${encodeURIComponent(markerId)}` | updateJobDocumentMarker:260 | `documentId: string, markerId: string, state: 'pending' \| 'confirmed',` | `Promise<{ record: JobDocumentRecord }>` |
| POST | `/job-documents/preview` | previewJobDocument:143 | `input: JobDocumentInput` | `Promise<JobDocumentPreview>` |
| POST | `/job-documents/tasks` | createJobDocumentTask:154 | `input: JobDocumentInput` | `Promise<JobDocumentTask>` |
| GET | `/job-documents/tasks/${encodeURIComponent(taskId)}` | getJobDocumentTask:172 | `taskId: string` | `Promise<JobDocumentTask>` |
| POST | `/job-documents/tasks/${encodeURIComponent(taskId)}/cancel` | cancelJobDocumentTask:183 | `taskId: string` | `Promise<JobDocumentTask>` |
| POST | `/job-documents/tasks/${encodeURIComponent(taskId)}/retry` | retryJobDocumentTask:192 | `taskId: string,` | `Promise<JobDocumentTask & { retried_from?: string; preview?: TaskPreviewView }>` |
| POST | `/job-documents/tasks/${encodeURIComponent(taskId)}/start` | startJobDocumentTask:165 | `taskId: string` | `Promise<JobDocumentTask>` |

#### 求职目标 `job-targets-api.ts`（前缀 `/job-targets`, `/resume-versions`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| DELETE | `/job-targets/${targetId}` | deleteJobTarget:67 | `targetId: number` | `Promise<{ deleted: boolean; cancelled_running_tasks: number }>` |
| PUT | `/job-targets/${targetId}` | updateJobTarget:53 | `targetId: number, payload: { position_name?: string \| null; jd?: string; company?: string \| null },` | `Promise<JobTarget>` |
| GET | `/job-targets/${targetId}/deletion-impact` | getJobTargetDeletionImpact:63 | `targetId: number` | `Promise<JobTargetImpact>` |
| GET | `/resume-versions/${versionId}/job-targets` | listJobTargets:30 | `versionId: number` | `Promise<JobTarget[]>` |
| POST | `/resume-versions/${versionId}/job-targets` | createJobTarget:39 | `versionId: number, payload: { jd: string; position_name?: string; company?: string \| null },` | `Promise<JobTarget>` |

#### 匹配 `matching-api.ts`（前缀 `/matching-preview`, `/matching-records`, `/matching-tasks`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/matching-preview` | previewMatching:108 | `input: MatchingInput` | `Promise<MatchingPreview>` |
| GET | `/matching-records${query}` | listMatchingRecords:145 | `jobTargetId?: number` | `Promise<MatchingRecord[]>` |
| GET | `/matching-records/${encodeURIComponent(recordId)}` | getMatchingRecord:151 | `recordId: string` | `Promise<MatchingRecord>` |
| POST | `/matching-tasks` | createMatchingTask:116 | `input: MatchingInput` | `Promise<MatchingTask>` |
| GET | `/matching-tasks/${encodeURIComponent(taskId)}` | getMatchingTask:128 | `taskId: string` | `Promise<MatchingTask>` |
| POST | `/matching-tasks/${encodeURIComponent(taskId)}/cancel` | cancelMatchingTask:136 | `taskId: string` | `Promise<MatchingTask>` |
| POST | `/matching-tasks/${encodeURIComponent(taskId)}/retry` | retryMatchingTask:140 | `taskId: string` | `Promise<MatchingTask & { retried_from?: string }>` |
| POST | `/matching-tasks/${encodeURIComponent(taskId)}/start` | startMatchingTask:124 | `taskId: string` | `Promise<MatchingTask>` |

#### 模型配置 `model-config-api.ts`（前缀 `/model-configs`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| GET | `/model-configs` | listModelConfigs:30 | `-` | `Promise<ModelConfig[]>` |
| POST | `/model-configs` | createModelConfig:35 | `config: ModelConfigInput` | `Promise<ModelConfig>` |
| DELETE | `/model-configs/${id}` | deleteModelConfig:54 | `id: number` | `Promise<void>` |
| PUT | `/model-configs/${id}` | updateModelConfig:42 | `id: number, config: ModelConfigInput` | `Promise<ModelConfig>` |
| DELETE | `/model-configs/${id}/api-key` | clearModelConfigApiKey:58 | `id: number` | `Promise<ModelConfig>` |
| POST | `/model-configs/${id}/confirm-resume-outbound` | confirmResumeOutbound:67 | `id: number` | `Promise<ModelConfig>` |
| POST | `/model-configs/${id}/select` | selectModelConfig:49 | `id: number` | `Promise<ModelConfig>` |
| POST | `/model-configs/${id}/test-connection` | testModelConfig:63 | `id: number` | `Promise<{ success: boolean; category: string; technical_detail?: string \| null }>` |

#### 优化 `optimization-api.ts`（前缀 `/optimization-tasks`, `/resume-polish-preview`, `/resume-polish-tasks`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/optimization-tasks` | createOptimizationTask:61 | `input: OptimizationInput` | `Promise<OptimizationTask>` |
| GET | `/optimization-tasks/${encodeURIComponent(taskId)}` | getOptimizationTask:73 | `taskId: string` | `Promise<OptimizationTask>` |
| POST | `/optimization-tasks/${encodeURIComponent(taskId)}/cancel` | cancelOptimizationTask:85 | `taskId: string` | `Promise<OptimizationTask>` |
| POST | `/optimization-tasks/${encodeURIComponent(taskId)}/retry` | retryOptimizationTask:98 | `taskId: string` | `Promise<RetryPreview>` |
| POST | `/optimization-tasks/${encodeURIComponent(taskId)}/start` | startOptimizationTask:77 | `taskId: string` | `Promise<OptimizationTask>` |
| POST | `/resume-polish-preview` | previewFullResumePolish:65 | `input: FullResumePolishInput` | `Promise<FullResumePreview>` |
| POST | `/resume-polish-tasks` | createFullResumePolishTask:69 | `input: FullResumePolishInput` | `Promise<OptimizationTask>` |

#### 结果/诊断记录 `results-api.ts`（前缀 `/clear-all`, `/diagnosis-records`, `/optimization-records`, `/results`, `/resume`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| DELETE | `/clear-all` | clearAllLocalData:54 | `-` | `Promise<void>` |
| DELETE | `/diagnosis-records/${encodeURIComponent(id)}` | deleteDiagnosisRecord:28 | `id: string` | `Promise<void>` |
| GET | `/diagnosis-records/${encodeURIComponent(id)}` | getDiagnosisRecord:25 | `id: string` | `Promise<DiagnosisResult>` |
| DELETE | `/optimization-records/${encodeURIComponent(id)}` | deleteOptimizationRecord:27 | `id: string` | `Promise<void>` |
| GET | `/optimization-records/${encodeURIComponent(id)}` | getOptimizationRecord:24 | `id: string` | `Promise<OptimizationResult>` |
| GET | `/results` | listResults:23 | `-` | `Promise<ResultRecord[]>` |
| DELETE | `/resume/current` | deleteCurrentResume:39 | `-` | `Promise<void>` |
| GET | `/resume/current` | getCurrentResumeForExport:26 | `-` | `Promise<CurrentResumeSource \| null>` |

#### 简历 `resume-api.ts`（前缀 `/resume`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| GET | `/resume/current` | getCurrentResume:6 | `-` | `Promise<StructuredResume \| null>` |
| PUT | `/resume/current` | saveResume:13 | `rawText: string, versionName?: string` | `Promise<StructuredResume>` |
| POST | `/resume/current/parse` | retryParseResume:27 | `-` | `Promise<StructuredResume>` |
| POST | `/resume/current/parse-preview` | previewResumeParse:66 | `rawText: string, rawRevision: number, structureRevision: number` | `Promise<StructuredResume>` |
| PUT | `/resume/current/replace` | replaceResume:80 | `rawText: string, rawRevision: number, structureRevision: number, versionName?: string` | `Promise<StructuredResume>` |
| PUT | `/resume/current/source` | saveRawResumeText:52 | `rawText: string` | `Promise<StructuredResume>` |
| PUT | `/resume/current/structured` | saveStructuredResume:34 | `resume: StructuredResume` | `Promise<StructuredResume>` |

#### 简历编辑历史 `resume-history-api.ts`（前缀 `/resume`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| GET | `/resume/current/history` | listResumeHistory:37 | `-` | `Promise<{ history: ResumeHistoryEntry[] }>` |
| GET | `/resume/current/history/${entryId}` | getResumeHistoryEntry:42 | `entryId: number` | `Promise<{ entry: ResumeHistoryEntryDetail }>` |
| POST | `/resume/current/history/${entryId}/restore` | restoreResumeHistoryEntry:52 | `entryId: number, rawRevision: number, structureRevision: number,` | `Promise<HistoryRestoreResult>` |

#### 简历版本 `resume-versions-api.ts`（前缀 `/resume-versions`, `/running-tasks`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| GET | `/resume-versions` | listResumeVersions:99 | `-` | `Promise<ResumeVersionList>` |
| POST | `/resume-versions` | createResumeVersion:113 | `payload: { name: string job_category?: string \| null target_role?: string \| null industry?: string \| null company?: string \| null }` | `Promise<ResumeVersion>` |
| DELETE | `/resume-versions/${versionId}` | deleteResumeVersion:164 | `versionId: number` | `Promise<{ deleted: boolean; selected_id: number \| null }>` |
| PUT | `/resume-versions/${versionId}` | updateResumeVersion:133 | `versionId: number, payload: { name?: string \| null job_category?: string \| null target_role?: string \| null industry?: string \| null company?: string \| null },` | `Promise<ResumeVersion>` |
| GET | `/resume-versions/${versionId}/compare` | fetchResumeVersionCompare:211 | `versionId: number` | `Promise<ResumeVersionCompare>` |
| GET | `/resume-versions/${versionId}/deletion-impact` | getResumeVersionDeletionImpact:158 | `versionId: number` | `Promise<ResumeVersionImpact>` |
| POST | `/resume-versions/${versionId}/duplicate` | duplicateResumeVersion:151 | `versionId: number` | `Promise<ResumeVersion>` |
| POST | `/resume-versions/${versionId}/select` | selectResumeVersion:144 | `versionId: number` | `Promise<ResumeVersion>` |
| DELETE | `/resume-versions/${versionId}/source-file` | deleteSourceFile:202 | `versionId: number` | `Promise<void>` |
| GET | `/resume-versions/${versionId}/source-file` | getSourceFileInfo:188 | `versionId: number` | `Promise<SourceFileInfo \| null>` |
| POST | `/resume-versions/import` | importResumeFile:181 | `file: File, options: { keepSource?: boolean; versionName?: string } = {},` | `Promise<{ version: ResumeVersion; resume: StructuredResume }>` |
| GET | `/running-tasks` | listRunningTasks:168 | `-` | `Promise<{ tasks: RunningTask[]; count: number }>` |

#### 风险 `risk-api.ts`（前缀 `/risk`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/risk/checks` | createRiskCheck:78 | `-` | `Promise<RiskRecord>` |
| GET | `/risk/records` | listRiskRecords:89 | `-` | `Promise<{ records: RiskRecord[] resume_id: number \| null resume_name: string \| null }>` |
| DELETE | `/risk/records/${recordId}` | deleteRiskRecord:117 | `recordId: string` | `Promise<void>` |
| GET | `/risk/records/${recordId}` | getRiskRecord:94 | `recordId: string` | `Promise<RiskRecord>` |
| PATCH | `/risk/records/${recordId}/findings/${findingId}` | updateRiskFindingState:106 | `recordId: string, findingId: string, payload: { state: RiskFindingState \| null; note?: string \| null },` | `Promise<RiskRecord>` |

#### 建议 `suggestions-api.ts`（前缀 `/suggestions`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/suggestions/apply` | applySuggestionActions:61 | `actions: SuggestionAction[]` | `Promise<SuggestionApplyResult>` |
| GET | `/suggestions/pending` | listPendingSuggestions:55 | `-` | `Promise<SuggestionReview>` |

#### 定向优化 `targeted-optimization-api.ts`（前缀 `/targeted-optimization-preview`, `/targeted-optimization-records`, `/targeted-optimization-tasks`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| POST | `/targeted-optimization-preview` | previewTargetedOptimization:106 | `input: TargetedOptimizationInput` | `Promise<TargetedOptimizationPreview>` |
| GET | `/targeted-optimization-records${query}` | listTargetedOptimizationRecords:146 | `jobTargetId?: number` | `Promise<TargetedRecord[]>` |
| GET | `/targeted-optimization-records/${encodeURIComponent(recordId)}` | getTargetedOptimizationRecord:152 | `recordId: string` | `Promise<TargetedRecord>` |
| POST | `/targeted-optimization-tasks` | createTargetedOptimizationTask:116 | `input: TargetedOptimizationInput` | `Promise<TargetedTask>` |
| GET | `/targeted-optimization-tasks/${encodeURIComponent(taskId)}` | getTargetedOptimizationTask:129 | `taskId: string` | `Promise<TargetedTask>` |
| POST | `/targeted-optimization-tasks/${encodeURIComponent(taskId)}/cancel` | cancelTargetedOptimizationTask:137 | `taskId: string` | `Promise<TargetedTask>` |
| POST | `/targeted-optimization-tasks/${encodeURIComponent(taskId)}/retry` | retryTargetedOptimizationTask:141 | `taskId: string` | `Promise<TargetedTask & { retried_from?: string }>` |
| POST | `/targeted-optimization-tasks/${encodeURIComponent(taskId)}/start` | startTargetedOptimizationTask:125 | `taskId: string` | `Promise<TargetedTask>` |

#### 模板 `templates-api.ts`（前缀 `/templates`）

| 方法 | 路径 | 调用方 | 参数 | 响应 |
|------|------|--------|------|------|
| GET | `/templates` | listTemplates:88 | `-` | `Promise<Template[]>` |
| POST | `/templates` | createTemplate:98 | `input: TemplateInput` | `Promise<Template>` |
| DELETE | `/templates/${id}` | deleteTemplate:115 | `id: number` | `Promise<void>` |
| GET | `/templates/${id}` | getTemplate:93 | `id: number` | `Promise<Template>` |
| PUT | `/templates/${id}` | updateTemplate:103 | `id: number, input: Partial<TemplateInput>` | `Promise<Template>` |
| POST | `/templates/${id}/${enabled ? 'enable' : 'disable'}` | setTemplateEnabled:108 | `id: number, enabled: boolean` | `Promise<Template>` |
| GET | `/templates/${id}/export` | exportTemplateFile:131 | `id: number` | `Promise<{ blob: Blob; filename: string }>` |
| POST | `/templates/import` | importTemplate:125 | `file: File, options: ImportOptions = {}` | `Promise<Template>` |

