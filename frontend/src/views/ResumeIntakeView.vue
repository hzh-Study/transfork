<script setup lang="ts">
import { computed, nextTick, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useResumeStore } from '../stores/resume'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { useJobTargetsStore } from '../stores/jobTargets'
import ResumeHistoryDialog from '../components/ResumeHistoryDialog.vue'
import type { ResumeSection, StructuredResume } from '../domain/resume'
import { confirmResumeOutbound, listModelConfigs } from '../domain/model-config-api'
import type { ModelConfig } from '../domain/model-config-api'
import { createFullResumePolishTask, createOptimizationTask, optimizationEventsUrl, previewFullResumePolish, retryOptimizationTask, startOptimizationTask } from '../domain/optimization-api'
import { deleteCurrentResume, clearAllLocalData } from '../domain/results-api'
import type { FullResumePreview, OptimizationTask, RetryPreview } from '../domain/optimization-api'
import { deleteSourceFile, getSourceFileInfo, importResumeFile, sourceFileDownloadUrl } from '../domain/resume-versions-api'
import type { ResumeVersionImpact, SourceFileInfo } from '../domain/resume-versions-api'
import { retrySnapshotText } from '../domain/retry-snapshot'
import {
  DEFAULT_OPTIMIZATION_STRENGTH,
  JOB_CATEGORIES,
  OPTIMIZATION_STRENGTHS,
  ROLE_RULE_SCOPE_NOTE,
  STRENGTH_DESCRIPTIONS,
} from '../domain/role-rules'

const store = useResumeStore()
const versionsStore = useResumeVersionsStore()
const jobTargetsStore = useJobTargetsStore()
// 修改历史（工单 03）：查看/恢复当前选中版本的历史状态
const historyOpen = ref(false)
const historyRestoreDisabled = computed(() => stale.value || store.saveStatus !== 'saved')
const historyRestoreHint = computed(() => {
  if (sourceChanged.value) return '原始简历文本有未保存的修改；请先预览并确认重解析后再恢复历史。'
  if (store.isStale) return '原始简历文本已修改，过期结构化内容不可恢复。'
  if (store.saveStatus !== 'saved') return '结构化编辑尚未保存完成，请稍候再恢复。'
  return ''
})
const draft = ref('')
const markdownInput = ref<HTMLInputElement>()
const preview = ref<StructuredResume | null>(null)
const previewOpen = ref(false)
const replacingImport = ref(false)
const draftIsUnpersisted = ref(false)
let saveTimer: ReturnType<typeof setTimeout> | undefined
const hasResume = computed(() => Boolean(store.resume))
const modelConfigs = ref<ModelConfig[]>([])
const sourceChanged = computed(() => Boolean(store.resume && draft.value !== store.resume.rawText))
const stale = computed(() => Boolean(store.isStale || sourceChanged.value))
const optimizationOpen = ref(false)
const selectedEntry = ref<{ sectionIndex: number; entryIndex: number; sectionType: string; text: string } | null>(null)
const additionalRequest = ref('')
// 自我评价优化的目标岗位（工单 07 第 12 条）：预填已选岗位目标的职位名称，可编辑/清空
const targetPosition = ref('')
const allowIdentityInfo = ref(false)
// 岗位类别 + 优化强度（工单 09）：打开对话框时预填版本默认类别与中度，可单次覆盖
const optimizationCategory = ref<string>('通用')
const optimizationStrength = ref<string>(DEFAULT_OPTIMIZATION_STRENGTH)
const polishCategory = ref<string>('通用')
const polishStrength = ref<string>(DEFAULT_OPTIMIZATION_STRENGTH)
const versionDefaultCategory = computed(() => versionsStore.selected?.job_category ?? '通用')
const strengthHint = (value: string) => STRENGTH_DESCRIPTIONS[value] ?? ''
const optimizationTask = ref<OptimizationTask | null>(null)
const optimizationPreview = ref('')
const polishOpen = ref(false)
const polishPreview = ref<FullResumePreview | null>(null)
const polishAllowIdentityInfo = ref(false)
const polishTask = ref<OptimizationTask | null>(null)
const optimizationRetryPreview = ref(false)
const polishRetryPreview = ref(false)

type WatchTarget = 'optimization' | 'polish'
// 按 key 存任务与事件源：两个目标共享同一套监听逻辑
const optimizationWatchers: Record<WatchTarget, { task: typeof optimizationTask; source: EventSource | null }> = {
  optimization: { task: optimizationTask, source: null },
  polish: { task: polishTask, source: null },
}

onMounted(async () => {
  await Promise.all([store.load(), versionsStore.load()])
  draft.value = store.resume?.rawText ?? ''
  modelConfigs.value = await listModelConfigs().catch(() => [])
  if (versionsStore.selectedId !== null) await jobTargetsStore.load(versionsStore.selectedId)
  await refreshSourceFile()
})

// 风险检测跳转（工单 07）：?section=<类型>&entry=<序号> 时滚动到对应简历条目
const route = useRoute()
watch(
  () => [route.query.section, route.query.entry, store.resume, store.loading] as const,
  async () => {
    const sectionType = typeof route.query.section === 'string' ? route.query.section : ''
    if (!sectionType || store.loading || !store.resume) return
    await nextTick()
    const entryRaw = route.query.entry
    const entryIndex = typeof entryRaw === 'string' && entryRaw !== '' ? Number(entryRaw) : null
    const entryEl =
      entryIndex !== null && Number.isInteger(entryIndex)
        ? document.getElementById(`resume-entry-${sectionType}-${entryIndex}`)
        : null
    const target = entryEl ?? document.getElementById(`resume-section-${sectionType}`)
    target?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  },
  { immediate: true },
)

// 切换简历版本后重载该版本的岗位目标（选择状态随版本从本地恢复）
watch(
  () => versionsStore.selectedId,
  (versionId) => {
    if (versionId !== null) void jobTargetsStore.load(versionId)
  },
)

// —— PDF/.docx 导入（工单 05）：选文件 → 确认对话框 → 仅成功后创建新版本 ——
const MAX_IMPORT_BYTES = 20 * 1024 * 1024
const pdfDocxInput = ref<HTMLInputElement>()
const importDialogOpen = ref(false)
const importBusy = ref(false)
const importError = ref('')
const importFileName = ref('')
const importVersionName = ref('')
const importKeepSource = ref(false)
const pendingImportFile = ref<File | null>(null)
const sourceFile = ref<SourceFileInfo | null>(null)

function openPdfDocxImport() {
  importError.value = ''
  pdfDocxInput.value?.click()
}

function fileStem(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(0, dot) : name
}

function beginPdfDocxImport(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  pendingImportFile.value = file
  importFileName.value = file.name
  importVersionName.value = fileStem(file.name)
  importKeepSource.value = false
  importError.value = ''
  importDialogOpen.value = true
}

function cancelPdfDocxImport() {
  importDialogOpen.value = false
  pendingImportFile.value = null
  importError.value = ''
}

async function confirmPdfDocxImport() {
  const file = pendingImportFile.value
  if (!file || importBusy.value) return
  if (file.size > MAX_IMPORT_BYTES) {
    importError.value = '文件超过 20 MB 大小限制，请压缩或拆分后再导入。'
    return
  }
  const name = importVersionName.value.trim()
  if (!name) {
    importError.value = '版本名称不能为空'
    return
  }
  importBusy.value = true
  importError.value = ''
  try {
    await importResumeFile(file, { keepSource: importKeepSource.value, versionName: name })
    importDialogOpen.value = false
    pendingImportFile.value = null
    store.error = ''
    await versionsStore.load()
    await store.load()
    draft.value = store.resume?.rawText ?? ''
    draftIsUnpersisted.value = false
    await refreshSourceFile()
  } catch (cause) {
    // 提取/解析失败：后端未创建版本，保留对话框供修正重试
    importError.value = cause instanceof Error ? cause.message : '导入失败，未创建简历版本。'
  } finally {
    importBusy.value = false
  }
}

async function refreshSourceFile() {
  sourceFile.value = null
  if (versionsStore.selectedId === null) return
  try {
    sourceFile.value = await getSourceFileInfo(versionsStore.selectedId)
  } catch {
    sourceFile.value = null
  }
}

async function removeSourceFile() {
  if (versionsStore.selectedId === null || !sourceFile.value) return
  try {
    await deleteSourceFile(versionsStore.selectedId)
    sourceFile.value = null
  } catch (cause) {
    store.error = cause instanceof Error ? cause.message : '删除导入源文件失败。'
  }
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

watch(
  () => versionsStore.selectedId,
  () => { void refreshSourceFile() },
)

// 空状态（尚无任何简历版本）首次保存/导入前，先要求填写非空版本名称（工单 01 第 22 条）
const firstVersionOpen = ref(false)
const firstVersionName = ref('')
const firstVersionError = ref('')
type FirstVersionAction = 'paste' | 'import'
const firstVersionAction = ref<FirstVersionAction>('paste')
const pendingImportText = ref('')

function beginFirstVersion(action: FirstVersionAction, importText = '') {
  firstVersionAction.value = action
  pendingImportText.value = importText
  firstVersionName.value = ''
  firstVersionError.value = ''
  firstVersionOpen.value = true
}

async function confirmFirstVersion() {
  const name = firstVersionName.value.trim()
  if (!name) {
    firstVersionError.value = '版本名称不能为空'
    return
  }
  firstVersionError.value = ''
  const action = firstVersionAction.value
  const importText = pendingImportText.value
  try {
    if (action === 'paste') {
      await store.save(draft.value, name)
      draftIsUnpersisted.value = false
      firstVersionOpen.value = false
    } else {
      draft.value = importText
      await store.save(importText, name)
      draftIsUnpersisted.value = false
      firstVersionOpen.value = false
    }
    await versionsStore.load()
  } catch (cause) {
    // 解析或保存失败：后端不创建版本，保留草稿供重试
    firstVersionError.value = cause instanceof Error ? cause.message : '保存失败，尚未创建简历版本。'
    if (action === 'import') draft.value = importText
  }
}

onBeforeUnmount(() => {
  clearTimeout(saveTimer)
  optimizationWatchers.optimization.source?.close()
  optimizationWatchers.polish.source?.close()
})

function beginOptimization(sectionIndex: number, entryIndex: number, sectionType: string, text: string) {
  if (!store.resume || stale.value || store.saveStatus === 'unsaved' || !modelConfigs.value.some((config) => config.is_selected)) {
    store.error = '请先保存当前简历、配置并选择模型服务；过期或未保存内容不能发起 AI 操作。'
    return
  }
  selectedEntry.value = { sectionIndex, entryIndex, sectionType, text }
  optimizationPreview.value = text.replace(/\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b/gi, '[已过滤身份信息]').replace(/(?<!\d)(?:\+?\d[\d ()-]{7,}\d)(?!\d)/g, '[已过滤身份信息]')
  additionalRequest.value = ''
  // 自我评价优化：目标岗位预填已选岗位目标的职位名称；无选择则留空（通用表达）
  targetPosition.value = sectionType === 'self_evaluation' ? (jobTargetsStore.selectedTarget?.position_name ?? '') : ''
  allowIdentityInfo.value = false
  // 预填版本默认类别与默认强度（中度）；用户可在本对话框内单次覆盖
  optimizationCategory.value = versionDefaultCategory.value
  optimizationStrength.value = DEFAULT_OPTIMIZATION_STRENGTH
  optimizationTask.value = null
  optimizationOpen.value = true
}

function beginWatchOptimizationTask(task: OptimizationTask, target: WatchTarget) {
  const watcher = optimizationWatchers[target]
  watcher.task.value = task
  watcher.source?.close()
  const source = new EventSource(optimizationEventsUrl(task.task_id))
  watcher.source = source
  source.addEventListener('status', (event) => {
    const status = JSON.parse((event as MessageEvent).data) as OptimizationTask
    watcher.task.value = { ...watcher.task.value!, ...status }
    if (['succeeded', 'failed', 'cancelled', 'timeout'].includes(status.status)) source.close()
  })
  source.onerror = () => {
    watcher.task.value = { ...watcher.task.value!, status: 'disconnected', error_category: '连接中断，可重新打开页面恢复任务。' }
    source.close()
  }
}

async function confirmOptimization() {
  if (!selectedEntry.value || !store.resume) return
  const selectedConfig = modelConfigs.value.find((config) => config.is_selected)
  if (!selectedConfig) return
  try {
    const confirmedConfig = await confirmResumeOutbound(selectedConfig.id)
    modelConfigs.value = modelConfigs.value.map((config) => config.id === confirmedConfig.id ? confirmedConfig : config)
    const task = await createOptimizationTask({
      raw_revision: store.resume.rawRevision ?? 1,
      section_type: selectedEntry.value.sectionType,
      entry_index: selectedEntry.value.entryIndex,
      entry_text: selectedEntry.value.text,
      additional_request: additionalRequest.value,
      // 清空目标岗位 → 不携带目标，模型按通用表达优化（工单 07 第 12 条）
      target_position: targetPosition.value.trim() || undefined,
      // 岗位类别与优化强度固定进本任务参数；重试由后端复制参数沿用（工单 09）
      job_category: optimizationCategory.value,
      strength: optimizationStrength.value,
      allow_identity_info: allowIdentityInfo.value,
      config_id: selectedConfig.id,
    })
    await startOptimizationTask(task.task_id)
    optimizationRetryPreview.value = false
    beginWatchOptimizationTask(task, 'optimization')
  } catch (cause) {
    store.error = cause instanceof Error ? cause.message : '无法创建优化任务。'
  }
}

async function openOptimizationRetryPreview() {
  // 服务端重试读取最新 is_selected；打开预览前重新拉取，保证展示与实际使用一致
  modelConfigs.value = await listModelConfigs().catch(() => modelConfigs.value)
  optimizationRetryPreview.value = true
}

function cancelOptimizationRetryPreview() {
  optimizationRetryPreview.value = false
}

async function confirmOptimizationRetry() {
  const failedTask = optimizationTask.value
  if (!failedTask) return
  try {
    const retried: RetryPreview = await retryOptimizationTask(failedTask.task_id)
    optimizationRetryPreview.value = false
    await startOptimizationTask(retried.task_id)
    beginWatchOptimizationTask(
      { task_id: retried.task_id, status: 'created', input_snapshot: retried.input_snapshot, service: retried.service, config_revision: retried.config_revision },
      'optimization',
    )
  } catch (cause) {
    store.error = cause instanceof Error ? cause.message : '无法重试优化任务。'
    optimizationRetryPreview.value = false
  }
}

function cancelOptimizationPreview() {
  optimizationOpen.value = false
  selectedEntry.value = null
  optimizationTask.value = null
  optimizationRetryPreview.value = false
  optimizationWatchers.optimization.source?.close()
}

const selectedModelConfig = computed(() => modelConfigs.value.find((config) => config.is_selected))

async function beginFullResumePolish() {
  const resume = store.resume
  const selectedConfig = modelConfigs.value.find((config) => config.is_selected)
  if (!resume || stale.value || store.saveStatus === 'unsaved' || !selectedConfig) {
    store.error = '全文润色需要已保存、未过期的当前结构化简历和当前模型配置；请先保存并刷新后再发起。'
    return
  }
  polishOpen.value = true
  polishPreview.value = null
  polishTask.value = null
  polishAllowIdentityInfo.value = false
  // 预填版本默认类别与默认强度（中度）；可单次覆盖（工单 09）
  polishCategory.value = versionDefaultCategory.value
  polishStrength.value = DEFAULT_OPTIMIZATION_STRENGTH
  try {
    polishPreview.value = await previewFullResumePolish({
      raw_revision: resume.rawRevision ?? 1,
      allow_identity_info: polishAllowIdentityInfo.value,
      config_id: selectedConfig.id,
    })
  } catch (cause) {
    polishOpen.value = false
    store.error = cause instanceof Error ? cause.message : '无法生成全文润色发送预览。'
  }
}

async function updateFullResumePolishPreview() {
  const resume = store.resume
  const selectedConfig = modelConfigs.value.find((config) => config.is_selected)
  if (!resume || !selectedConfig || !polishOpen.value) return
  try {
    polishPreview.value = await previewFullResumePolish({
      raw_revision: resume.rawRevision ?? 1,
      allow_identity_info: polishAllowIdentityInfo.value,
      config_id: selectedConfig.id,
    })
  } catch (cause) {
    store.error = cause instanceof Error ? cause.message : '无法更新全文润色发送预览。'
  }
}

async function confirmFullResumePolish() {
  const resume = store.resume
  const selectedConfig = modelConfigs.value.find((config) => config.is_selected)
  if (!resume || !selectedConfig || !polishPreview.value) return
  try {
    const confirmedConfig = await confirmResumeOutbound(selectedConfig.id)
    modelConfigs.value = modelConfigs.value.map((config) => config.id === confirmedConfig.id ? confirmedConfig : config)
    const task = await createFullResumePolishTask({
      raw_revision: resume.rawRevision ?? 1,
      allow_identity_info: polishAllowIdentityInfo.value,
      // 岗位类别与优化强度固定进本任务参数（工单 09）
      job_category: polishCategory.value,
      strength: polishStrength.value,
      config_id: selectedConfig.id,
    })
    await startOptimizationTask(task.task_id)
    polishRetryPreview.value = false
    beginWatchOptimizationTask(task, 'polish')
  } catch (cause) {
    store.error = cause instanceof Error ? cause.message : '无法创建全文润色任务。'
  }
}

async function openPolishRetryPreview() {
  // 服务端重试读取最新 is_selected；打开预览前重新拉取，保证展示与实际使用一致
  modelConfigs.value = await listModelConfigs().catch(() => modelConfigs.value)
  polishRetryPreview.value = true
}

function cancelPolishRetryPreview() {
  polishRetryPreview.value = false
}

async function confirmPolishRetry() {
  const failedTask = polishTask.value
  if (!failedTask) return
  try {
    const retried: RetryPreview = await retryOptimizationTask(failedTask.task_id)
    polishRetryPreview.value = false
    await startOptimizationTask(retried.task_id)
    beginWatchOptimizationTask(
      { task_id: retried.task_id, status: 'created', input_snapshot: retried.input_snapshot, service: retried.service, config_revision: retried.config_revision },
      'polish',
    )
  } catch (cause) {
    store.error = cause instanceof Error ? cause.message : '无法重试全文润色任务。'
    polishRetryPreview.value = false
  }
}

function cancelFullResumePolish() {
  polishOpen.value = false
  polishPreview.value = null
  polishTask.value = null
  polishRetryPreview.value = false
  optimizationWatchers.polish.source?.close()
}

async function submit() {
  if (!draft.value.trim()) return
  if (!versionsStore.versions.length) {
    beginFirstVersion('paste')
    return
  }
  if (!hasResume.value) {
    try { await store.save(draft.value); draftIsUnpersisted.value = false } catch { /* error is visible */ }
    return
  }
  await prepareReparse()
}

async function retry() { try { await store.retry() } catch { /* error is visible */ } }

async function prepareReparse() {
  try { preview.value = await store.previewReparse(draft.value); previewOpen.value = true }
  catch (cause) { store.error = cause instanceof Error ? cause.message : '重新解析失败，当前简历未更改。' }
}

function cancelPreview() {
  previewOpen.value = false
  preview.value = null
  if (replacingImport.value) draft.value = store.resume?.rawText ?? ''
  replacingImport.value = false
}

async function confirmReparse() {
  try {
    await store.confirmReparse(draft.value, replacingImport.value)
    previewOpen.value = false; preview.value = null; replacingImport.value = false; draftIsUnpersisted.value = false
  } catch { /* error is visible */ }
}

function openMarkdownImport() { markdownInput.value?.click() }

async function importMarkdown(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  const incomingText = await file.text()
  if (!versionsStore.versions.length) {
    // 空状态导入：先填写非空版本名称，解析并保存成功后才创建并选中版本
    input.value = ''
    beginFirstVersion('import', incomingText)
    return
  }
  if (hasResume.value && !window.confirm('导入新简历将替换当前简历。新内容解析成功并确认后才会替换，取消或失败时保留当前简历。是否继续？')) { input.value = ''; return }
  store.error = ''
  if (hasResume.value) {
    draft.value = incomingText; replacingImport.value = true
    try { preview.value = await store.previewReparse(incomingText, true); draft.value = store.resume?.rawText ?? incomingText; previewOpen.value = true }
    catch (cause) { store.error = cause instanceof Error ? cause.message : '新简历解析失败，当前简历未更改。'; draft.value = store.resume?.rawText ?? ''; replacingImport.value = false }
  } else { draft.value = incomingText; draftIsUnpersisted.value = true }
  input.value = ''
}

function updateSection(sectionIndex: number, value: string) {
  if (!store.resume || stale.value) return
  const sections = structuredClone(store.resume.sections); const section = sections[sectionIndex]; if (!section) return
  section.entries = value.split(/\n\s*\n/).filter((entry) => entry.trim()); store.resume.sections = sections; queueStructuredSave(sections)
}

function updateEntry(sectionIndex: number, entryIndex: number, value: string) {
  if (!store.resume || stale.value) return
  const section = store.resume.sections[sectionIndex]; if (!section) return
  section.entries[entryIndex] = value; queueStructuredSave(store.resume.sections)
}

function addEntry(sectionIndex: number) {
  if (!store.resume || stale.value) return
  const sections = structuredClone(store.resume.sections); const section = sections[sectionIndex]; if (!section) return
  section.entries.push(''); store.resume.sections = sections; queueStructuredSave(sections)
}

function deleteEntry(sectionIndex: number, entryIndex: number) {
  if (!store.resume || stale.value) return
  const sections = structuredClone(store.resume.sections); const section = sections[sectionIndex]; if (!section) return
  section.entries.splice(entryIndex, 1); store.resume.sections = sections; queueStructuredSave(sections)
}

function queueStructuredSave(sections: ResumeSection[]) {
  clearTimeout(saveTimer); draftIsUnpersisted.value = true; store.saveStatus = 'saving'
  saveTimer = setTimeout(async () => {
    try {
      const draftText = JSON.stringify(sections); await store.saveSections(sections)
      if (store.resume && JSON.stringify(store.resume.sections) !== draftText) store.resume.sections.splice(0, store.resume.sections.length, ...sections)
      draftIsUnpersisted.value = store.saveStatus === 'unsaved'
    } catch { draftIsUnpersisted.value = true }
  }, 250)
}

async function copyUnsavedDraft() {
  const content = store.resume?.sections.map((section) => `## ${section.title}\n${section.entries.join('\n\n')}`).join('\n\n') ?? draft.value
  try { await navigator.clipboard.writeText(`【未保存草稿】\n${content}`); store.error = '已复制未保存草稿；该内容尚未保存到当前简历。' }
  catch { store.error = '无法访问剪贴板。未保存草稿仍保留在页面中。' }
}

// 未保存草稿导出（MVP 行为）：仅纯文本/Markdown，文件内明确标注未保存状态与来源版本
const draftExportFormat = ref<'markdown' | 'text'>('markdown')

function exportUnsavedDraft() {
  const body = store.resume?.sections.map((section) => `## ${section.title}\n${section.entries.join('\n\n')}`).join('\n\n') ?? draft.value
  const markdown = draftExportFormat.value === 'markdown'
  const text = markdown ? body : body.replace(/^##\s+/gm, '')
  const versionName = versionsStore.selected?.name ?? ''
  const content = `【未保存草稿】\n来源：当前结构化简历\n简历版本：${versionName || '未命名版本'}\n\n${text}`
  const blob = new Blob([content], { type: markdown ? 'text/markdown;charset=utf-8' : 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url; link.download = `offresume-unsaved-draft.${markdown ? 'md' : 'txt'}`; link.click(); URL.revokeObjectURL(url)
  store.error = `已导出未保存草稿（${markdown ? 'Markdown' : '纯文本'}）；该内容尚未保存到当前简历。`
}

watch(draft, (value) => { if (store.resume) store.isStale = value !== store.resume.rawText })

// 版本切换/删除等 load() 重载带回不同原文时，草稿跟随新版本内容
// （含从比较对话框跳回对应版本）；保存/重解析响应不触发，不会覆盖正在输入的草稿
watch(
  () => store.contentRevision,
  () => {
    draft.value = store.resume?.rawText ?? ''
  },
)

const confirmDialog = ref<'delete-resume' | 'clear-all' | null>(null)
const deleteImpact = ref<ResumeVersionImpact | null>(null)
const deleteImpactError = ref('')
const deleteImpactLoading = ref(false)

async function beginDeleteResume() {
  confirmDialog.value = 'delete-resume'
  deleteImpact.value = null
  deleteImpactError.value = ''
  deleteImpactLoading.value = true
  try {
    // 版本列表可能尚未加载完成（与简历内容并发拉取）；先补齐再取影响，
    // 避免 selectedId 为空时对话框停留在无版本名的兜底文案
    if (versionsStore.selectedId === null) await versionsStore.load()
    const targetId = versionsStore.selectedId
    if (targetId !== null) {
      deleteImpact.value = await versionsStore.fetchDeletionImpact(targetId)
    } else {
      deleteImpactError.value = '当前没有选中的简历版本，无法读取删除影响。'
    }
  } catch (cause) {
    deleteImpactError.value = cause instanceof Error ? cause.message : '读取删除影响失败。'
  } finally {
    deleteImpactLoading.value = false
  }
}
function beginClearAll() { confirmDialog.value = 'clear-all' }

async function confirmDeleteResume() {
  try {
    await deleteCurrentResume()
    store.resume = null
    draft.value = ''
    store.error = '当前简历及其关联数据已永久删除。'
    await versionsStore.load()
  } catch (cause) { store.error = cause instanceof Error ? cause.message : '删除失败。' }
  finally { confirmDialog.value = null; deleteImpact.value = null }
}

async function confirmClearAll() {
  try {
    await clearAllLocalData()
    store.resume = null
    draft.value = ''
    modelConfigs.value = []
    store.error = '全部本地数据已清空。已发送到模型服务的内容无法由本地清除撤回。'
  } catch (cause) { store.error = cause instanceof Error ? cause.message : '清空失败。' }
  finally { confirmDialog.value = null }
}
</script>

<template>
  <div class="stack" data-od-id="page-resume-intake">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / RESUME INTAKE</div>
      <div class="row-between">
        <h1>OffResume 简历录入</h1>
        <div class="row">
          <span class="tag tag-ok">本地存储 · 无模型请求</span>
          <el-button v-if="hasResume" size="small" type="danger" plain @click="beginDeleteResume">删除当前简历</el-button>
          <el-button size="small" type="danger" @click="beginClearAll">清空全部数据</el-button>
        </div>
      </div>
      <p class="page-lead">简历保存在此实例的本地数据库。首次解析由本地规则完成，不会调用模型服务。</p>
    </header>

    <div class="grid-intake">
      <!-- 左：原始简历文本录入 -->
      <section class="panel" data-od-id="panel-raw-intake">
        <div class="panel-head">
          <h2>录入原始简历文本</h2>
          <span class="xs muted">支持粘贴纯文本，也可以导入 Markdown 文件。</span>
        </div>
        <div class="panel-body">
          <form @submit.prevent="submit">
            <div class="field">
              <label for="resume-text">原始简历文本</label>
              <el-input id="resume-text" v-model="draft" type="textarea" :rows="18" resize="vertical" maxlength="100000" show-word-limit placeholder="粘贴简历内容，例如：\n\n## 工作经历\n2021-2023 星河科技｜工程师\n- 负责服务开发" aria-label="原始简历文本" />
            </div>
            <p v-if="stale" role="status" class="status-bar status-warn mt-3">原始简历文本已修改。当前结构化内容已过期，只能查看；预览并确认重解析后才会替换。</p>
            <div class="row mt-4">
              <el-button type="primary" native-type="submit" :loading="store.saving" :disabled="!draft.trim()">{{ hasResume ? '预览并重新解析' : '保存并解析' }}</el-button>
              <el-button @click="openMarkdownImport">导入 Markdown</el-button>
              <el-button data-testid="open-import-pdf-docx" @click="openPdfDocxImport">导入 PDF/Word</el-button>
              <el-button v-if="hasResume && !stale && store.saveStatus === 'saved' && store.resume?.parseStatus === 'parsed'" @click="$router.push('/diagnosis')">全文诊断</el-button>
            </div>
            <input ref="markdownInput" class="hidden" type="file" accept=".md,.markdown,text/markdown,text/plain" aria-label="选择 Markdown 文件" @change="importMarkdown" />
            <input ref="pdfDocxInput" class="hidden" type="file" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" aria-label="选择 PDF 或 Word 文件" data-testid="import-file-input" @change="beginPdfDocxImport" />
            <div v-if="sourceFile && versionsStore.selectedId !== null" class="panel-inner mt-4" data-testid="source-file-info">
              <div class="row-between">
                <div class="grow">
                  <p class="xs muted">导入源文件</p>
                  <p class="small mt-2 break-all">{{ sourceFile.filename }}（{{ formatFileSize(sourceFile.size) }}，保留于 {{ sourceFile.created_at.slice(0, 10) }}）</p>
                </div>
                <div class="row">
                  <el-link type="primary" :href="sourceFileDownloadUrl(versionsStore.selectedId)" target="_blank" rel="noopener" data-testid="source-file-download">打开 / 下载</el-link>
                  <el-button size="small" type="danger" plain data-testid="source-file-delete" @click="removeSourceFile">单独删除源文件</el-button>
                </div>
              </div>
            </div>
            <p v-if="store.error" role="alert" class="status-bar status-err mt-4">{{ store.error }}</p>
            <div v-if="store.parseFailed && hasResume" class="mt-4">
              <el-button type="warning" plain :loading="store.saving" @click="retry">重试解析</el-button>
            </div>
            <div v-if="store.saveStatus === 'unsaved'" class="status-bar status-err mt-4">
              <div class="grow">
                <p>编辑草稿尚未保存。保存成功前不能用于 AI 操作；可复制或导出此草稿后再重试。</p>
                <div class="row mt-3">
                  <el-button size="small" @click="copyUnsavedDraft">复制未保存草稿</el-button>
                  <select v-model="draftExportFormat" aria-label="草稿导出格式" class="select" style="width: auto; min-height: 36px">
                    <option value="markdown">Markdown</option>
                    <option value="text">纯文本</option>
                  </select>
                  <el-button size="small" @click="exportUnsavedDraft">导出草稿</el-button>
                </div>
              </div>
            </div>
            <el-button v-if="hasResume && !stale && store.saveStatus !== 'unsaved'" class="mt-4" type="primary" plain @click="beginFullResumePolish">全文润色</el-button>
          </form>
        </div>
      </section>

      <!-- 右：结构化简历 -->
      <section class="panel" aria-labelledby="structured-resume-heading" data-od-id="panel-structured">
        <div class="panel-head">
          <h2 id="structured-resume-heading">结构化简历</h2>
          <div class="row">
            <el-button v-if="hasResume" size="small" data-testid="history-button" aria-label="打开修改历史" @click="historyOpen = true">修改历史</el-button>
            <span v-if="hasResume && !stale" role="status" class="tag" :class="store.saveStatus === 'saved' ? 'tag-ok' : 'tag-warn'">{{ store.saveStatus === 'saving' ? '保存中…' : store.saveStatus === 'unsaved' ? '未保存' : '已保存' }}</span>
          </div>
        </div>
        <div class="panel-body">
          <p class="xs muted mb-3">模块按原始简历中的出现顺序展示。</p>
          <div v-if="store.loading" class="center small muted mt-4 mb-4">正在读取本地简历…</div>
          <div v-else-if="!store.resume" class="empty">尚未保存简历。录入非空内容后即可查看解析结果。</div>
          <template v-else>
            <section v-for="(section, sectionIndex) in store.resume.sections" :key="`${section.order}-${section.type}`" :id="`resume-section-${section.type}`" class="resume-section" data-od-id="resume-section">
              <h4>{{ section.title }}</h4>
              <template v-if="section.type === 'work_experience' || section.type === 'project_experience'">
                <ol>
                  <li v-for="(entry, entryIndex) in section.entries" :key="entryIndex" :id="`resume-entry-${section.type}-${entryIndex}`">
                    <div class="entry-card" data-od-id="resume-entry">
                      <el-input v-if="!stale" :model-value="entry" type="textarea" :rows="Math.min(6, Math.max(2, entry.split('\n').length))" :aria-label="`${section.title}条目 ${entryIndex + 1}`" @update:model-value="(value: string) => updateEntry(sectionIndex, entryIndex, value)" />
                      <span v-else class="whitespace-pre-wrap">{{ entry }}</span>
                      <div v-if="!stale" class="entry-tools">
                        <el-button size="small" text type="danger" :aria-label="`删除${section.title}条目 ${entryIndex + 1}`" @click="deleteEntry(sectionIndex, entryIndex)">删除条目</el-button>
                        <el-button size="small" text type="primary" @click="beginOptimization(sectionIndex, entryIndex, section.type, entry)">优化此条经历</el-button>
                      </div>
                    </div>
                  </li>
                </ol>
                <el-button v-if="!stale" class="mt-2" size="small" :aria-label="`新增${section.title}条目`" @click="addEntry(sectionIndex)">新增条目</el-button>
              </template>
              <template v-else-if="section.type === 'personal_info' || section.type === 'education' || section.type === 'skills' || section.type === 'self_evaluation'">
                <el-input v-if="!stale" :model-value="section.entries.join('\n\n')" type="textarea" :rows="Math.min(8, Math.max(2, section.entries.join('\n').split('\n').length))" :aria-label="`${section.title}内容`" @input="(event: Event) => updateSection(sectionIndex, (event.target as HTMLTextAreaElement).value)" />
                <p v-else class="small dim whitespace-pre-wrap">{{ section.entries.join('\n\n') || '暂无条目' }}</p>
                <el-button v-if="section.type === 'self_evaluation' && !stale && section.entries.join('').trim()" class="mt-2" size="small" type="primary" aria-label="优化自我评价" data-testid="optimize-self-evaluation" @click="beginOptimization(sectionIndex, 0, 'self_evaluation', section.entries.join('\n\n'))">优化自我评价</el-button>
              </template>
            </section>
            <section class="resume-section" aria-labelledby="unrecognized-heading">
              <h4 id="unrecognized-heading">未识别内容</h4>
              <p class="xs muted mb-2">此内容保留自原始简历；如需归类，请修改原始简历文本后重新解析。</p>
              <template v-if="store.resume.unrecognizedSegments.length">
                <div v-for="(segment, index) in store.resume.unrecognizedSegments" :key="index" class="entry-card" data-od-id="unrecognized-segment">
                  <pre class="pre cn">{{ segment }}</pre>
                </div>
              </template>
              <p v-else class="small muted mt-2">没有未识别内容</p>
            </section>
          </template>
        </div>
      </section>
    </div>

    <footer class="proto-foot">
      <span>OffResume · 简历录入</span>
      <span>数据仅保存在本地实例，首次解析不调用模型服务</span>
    </footer>

    <el-dialog v-model="previewOpen" :title="replacingImport ? '确认替换当前简历' : '确认重新解析'" width="min(720px, 92vw)" :close-on-click-modal="false">
      <p class="mb-4 small dim">确认后，新解析结果会替换当前结构化简历，并覆盖尚未应用到原始简历文本的手动编辑。取消不会更改当前结构化简历。</p>
      <div v-if="preview" class="panel-inner stack-sm max-h-[50vh] overflow-y-auto">
        <section v-for="section in preview.sections" :key="`${section.order}-${section.type}`">
          <h4 class="mb-2">{{ section.title }}</h4>
          <p v-for="(entry, index) in section.entries" :key="index" class="mt-1 small dim whitespace-pre-wrap">{{ entry }}</p>
        </section>
        <section v-for="(fragment, index) in preview.unrecognizedSegments" :key="`unrecognized-${index}`">
          <h4 class="mb-2">未识别内容</h4>
          <p class="mt-1 small dim whitespace-pre-wrap">{{ fragment }}</p>
        </section>
      </div>
      <template #footer>
        <el-button @click="cancelPreview">取消</el-button>
        <el-button type="primary" :loading="store.saving" @click="confirmReparse">{{ replacingImport ? '确认替换' : '确认重新解析' }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="optimizationOpen" :title="selectedEntry?.sectionType === 'self_evaluation' ? '确认自我评价优化' : '确认单条经历优化'" width="min(680px, 92vw)" :close-on-click-modal="false">
      <template v-if="!optimizationTask">
        <p class="dim">接收服务：{{ modelConfigs.find((config) => config.is_selected)?.base_url || '未选择模型配置' }}</p>
        <p class="mt-1 dim">发送范围：{{ selectedEntry?.sectionType === 'self_evaluation' ? '自我评价内容、目标岗位及你的补充要求' : '仅当前工作/项目经历及你的补充要求' }}。模型服务政策和潜在费用由配置服务方决定。</p>
        <p class="mt-3 small muted">实际发送文本预览：</p>
        <pre class="pre mt-2">{{ optimizationPreview }}</pre>
        <el-checkbox v-model="allowIdentityInfo" class="mt-4">本次明确允许发送姓名、电话、邮箱或住址等直接身份信息</el-checkbox>
        <template v-if="selectedEntry?.sectionType === 'self_evaluation'">
          <label class="mt-4 field-label" for="self-eval-target-position">目标岗位</label>
          <el-input id="self-eval-target-position" v-model="targetPosition" placeholder="预填自已选岗位目标；清空则使用通用表达" aria-label="自我评价优化目标岗位" data-testid="self-eval-target-position" />
          <p class="mt-1 xs muted">来自已选择的岗位目标，可修改或清空；清空后按通用表达优化。</p>
        </template>
        <div class="grid-2 mt-4" data-testid="optimization-rules">
          <div>
            <label class="mb-2 field-label" for="optimization-category">岗位类别</label>
            <el-select id="optimization-category" v-model="optimizationCategory" class="w-full" aria-label="岗位类别" data-testid="optimization-category"><el-option v-for="category in JOB_CATEGORIES" :key="category" :label="category" :value="category" /></el-select>
            <p class="mt-1 xs muted">默认取版本默认类别（当前：{{ versionDefaultCategory }}）；本次选择只作用于该任务，不改版本默认值。</p>
          </div>
          <div>
            <label class="mb-2 field-label" for="optimization-strength">优化强度</label>
            <el-select id="optimization-strength" v-model="optimizationStrength" class="w-full" aria-label="优化强度" data-testid="optimization-strength"><el-option v-for="item in OPTIMIZATION_STRENGTHS" :key="item" :label="item" :value="item" /></el-select>
            <p class="mt-1 xs muted">{{ strengthHint(optimizationStrength) }}；默认中度。</p>
          </div>
        </div>
        <p class="mt-2 xs muted" data-testid="role-rule-scope-note">{{ ROLE_RULE_SCOPE_NOTE }}</p>
        <label class="mt-4 field-label">补充要求</label>
        <el-input v-model="additionalRequest" type="textarea" :rows="3" placeholder="可选：说明希望强调的表达方向" />
      </template>
      <template v-else-if="optimizationRetryPreview">
        <p class="small dim">重试将创建新任务，原任务状态保留不变。</p>
        <p class="mt-3 small muted">重试使用的输入（来自原任务快照）：</p>
        <pre class="pre mt-2">{{ retrySnapshotText(optimizationTask?.input_snapshot) }}</pre>
        <p class="mt-3 small muted">重试使用的模型配置（当前选定）：</p>
        <p class="mt-1 small dim">{{ selectedModelConfig?.base_url || '未选择模型配置' }}（模型：{{ selectedModelConfig?.model_name || '未知' }}，配置版本 {{ selectedModelConfig?.config_revision ?? '未知' }}）</p>
        <p class="mt-3 small muted">重试不会使用当前简历内容重新生成；如需按当前简历重新运行，请关闭后使用“优化此条经历”或“全文润色”。</p>
      </template>
      <template v-else>
        <p role="status" class="small dim">任务状态：{{ optimizationTask.status }}</p>
        <pre v-if="optimizationTask.output" class="pre mt-3">{{ optimizationTask.output }}</pre>
        <p v-if="optimizationTask.error_category" role="alert" class="mt-3 small" style="color: var(--danger)">{{ optimizationTask.error_category }}</p>
      </template>
      <template #footer>
        <template v-if="!optimizationTask">
          <el-button @click="cancelOptimizationPreview">取消</el-button>
          <el-button type="primary" @click="confirmOptimization">确认并发送</el-button>
        </template>
        <template v-else-if="optimizationRetryPreview">
          <el-button @click="cancelOptimizationRetryPreview">返回</el-button>
          <el-button type="primary" @click="confirmOptimizationRetry">确认重试</el-button>
        </template>
        <template v-else>
          <el-button v-if="optimizationTask.status === 'failed'" type="primary" @click="openOptimizationRetryPreview">重试</el-button>
          <el-button @click="optimizationOpen = false">关闭</el-button>
        </template>
      </template>
    </el-dialog>

    <el-dialog v-model="polishOpen" title="确认全文润色" width="min(760px, 92vw)" :close-on-click-modal="false">
      <template v-if="!polishTask && polishPreview">
        <p class="dim">接收服务：{{ polishPreview.service }}（模型：{{ polishPreview.model }}）</p>
        <p class="mt-1 dim">发送范围：{{ polishPreview.scope }}</p>
        <p class="mt-1 dim">模型服务方数据处理政策和潜在费用由该服务提供方决定；本实例不接收或中转模型请求。</p>
        <el-checkbox v-model="polishAllowIdentityInfo" class="mt-4" @change="updateFullResumePolishPreview">本次明确允许发送姓名、电话、邮箱或住址等直接身份信息</el-checkbox>
        <div class="grid-2 mt-4" data-testid="polish-rules">
          <div>
            <label class="mb-2 field-label" for="polish-category">岗位类别</label>
            <el-select id="polish-category" v-model="polishCategory" class="w-full" aria-label="岗位类别" data-testid="polish-category"><el-option v-for="category in JOB_CATEGORIES" :key="category" :label="category" :value="category" /></el-select>
            <p class="mt-1 xs muted">默认取版本默认类别（当前：{{ versionDefaultCategory }}）；本次选择只作用于该任务，不改版本默认值。</p>
          </div>
          <div>
            <label class="mb-2 field-label" for="polish-strength">优化强度</label>
            <el-select id="polish-strength" v-model="polishStrength" class="w-full" aria-label="优化强度" data-testid="polish-strength"><el-option v-for="item in OPTIMIZATION_STRENGTHS" :key="item" :label="item" :value="item" /></el-select>
            <p class="mt-1 xs muted">{{ strengthHint(polishStrength) }}；默认中度。</p>
          </div>
        </div>
        <p class="mt-2 xs muted" data-testid="polish-role-rule-scope-note">{{ ROLE_RULE_SCOPE_NOTE }}</p>
        <p class="mt-3 small muted">实际发送文本预览：</p>
        <pre class="pre mt-2">{{ polishPreview.final_text }}</pre>
      </template>
      <template v-else-if="polishTask && polishRetryPreview">
        <p class="small dim">重试将创建新任务，原任务状态保留不变。</p>
        <p class="mt-3 small muted">重试使用的输入（来自原任务快照）：</p>
        <pre class="pre mt-3">{{ retrySnapshotText(polishTask.input_snapshot) }}</pre>
        <p class="mt-3 small muted">重试使用的模型配置（当前选定）：</p>
        <p class="mt-1 small dim">{{ selectedModelConfig?.base_url || '未选择模型配置' }}（模型：{{ selectedModelConfig?.model_name || '未知' }}，配置版本 {{ selectedModelConfig?.config_revision ?? '未知' }}）</p>
        <p class="mt-3 small muted">重试不会使用当前简历内容重新生成；如需按当前简历重新运行，请关闭后使用“优化此条经历”或“全文润色”。</p>
      </template>
      <template v-else-if="polishTask">
        <p role="status" class="small dim">任务状态：{{ polishTask.status }}</p>
        <pre v-if="polishTask.output" class="pre mt-3">{{ polishTask.output }}</pre>
        <p v-if="polishTask.error_category" role="alert" class="mt-3 small" style="color: var(--danger)">{{ polishTask.error_category }}</p>
      </template>
      <template v-else>
        <p role="status" class="small muted">正在生成最终发送文本预览…</p>
      </template>
      <template #footer>
        <template v-if="!polishTask">
          <el-button @click="cancelFullResumePolish">取消</el-button>
          <el-button v-if="polishPreview" type="primary" @click="confirmFullResumePolish">确认并发送</el-button>
        </template>
        <template v-else-if="polishRetryPreview">
          <el-button @click="cancelPolishRetryPreview">返回</el-button>
          <el-button type="primary" @click="confirmPolishRetry">确认重试</el-button>
        </template>
        <template v-else>
          <el-button v-if="polishTask.status === 'failed'" type="primary" @click="openPolishRetryPreview">重试</el-button>
          <el-button @click="cancelFullResumePolish">关闭</el-button>
        </template>
      </template>
    </el-dialog>

    <el-dialog v-model="confirmDialog" title="确认操作" width="min(480px, 92vw)" :close-on-click-modal="false">
      <template v-if="confirmDialog === 'delete-resume'">
        <div v-if="deleteImpactLoading" class="center small muted mt-4">正在读取删除影响…</div>
        <template v-else-if="deleteImpactError">
          <p role="alert" class="small" style="color: var(--danger)">{{ deleteImpactError }}</p>
          <p class="mt-3 dim">确认永久删除当前简历版本及其关联数据吗？此操作不可撤销。</p>
        </template>
        <template v-else-if="deleteImpact">
          <p class="dim">确认永久删除版本“<strong>{{ deleteImpact.version.name }}</strong>”吗？以下关联数据将一并永久删除，应用内不提供恢复：</p>
          <ul class="bullets mt-3 small" aria-label="将一并删除的数据">
            <li>优化记录：{{ deleteImpact.optimization_records }} 条</li>
            <li>诊断记录：{{ deleteImpact.diagnosis_records }} 条</li>
            <li>生成任务：{{ deleteImpact.tasks }} 个（含输入快照 {{ deleteImpact.input_snapshots }} 份）</li>
            <li>其中运行中任务：{{ deleteImpact.running_tasks }} 个（将先取消并清除部分输出）</li>
            <li>修改历史：{{ deleteImpact.edit_history ?? 0 }} 条</li>
            <li>导入源文件：{{ deleteImpact.source_file ? '1 份（将一并删除）' : '无' }}</li>
          </ul>
          <p v-if="deleteImpact.is_last" role="alert" class="status-bar status-warn mt-3">
            这是最后一份简历版本，普通删除不允许删空；如需清空全部数据请使用「清空全部数据」。
          </p>
        </template>
        <p v-else class="dim">确认永久删除当前简历版本及其关联数据吗？此操作不可撤销。</p>
      </template>
      <template v-else-if="confirmDialog === 'clear-all'">
        <p class="dim">确认清空全部本地数据吗？此操作将删除全部简历版本、优化和诊断记录、生成任务、模型配置和 API Key，且不可撤销。已发送到模型服务的内容无法由本地清除撤回。应用外的导出文件和备份不受影响。</p>
      </template>
      <template #footer>
        <el-button @click="confirmDialog = null">取消</el-button>
        <el-button
          v-if="confirmDialog === 'delete-resume'"
          type="danger"
          data-testid="confirm-delete-resume"
          :disabled="deleteImpactLoading || Boolean(deleteImpact?.is_last) || Boolean(deleteImpactError)"
          @click="confirmDeleteResume"
        >
          确认删除
        </el-button>
        <el-button v-else type="danger" @click="confirmClearAll">确认清空</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="firstVersionOpen" title="先填写版本名称" width="min(440px, 92vw)" :close-on-click-modal="false">
      <p class="mb-3 small dim">这是第一份简历版本。名称必填（可重复），解析并保存成功后才会创建并选中该版本。</p>
      <label for="first-version-name" class="mb-2 field-label">版本名称</label>
      <el-input
        id="first-version-name"
        v-model="firstVersionName"
        placeholder="例如：我的简历"
        aria-label="版本名称"
        data-testid="first-version-name"
        @keyup.enter="confirmFirstVersion"
      />
      <p v-if="firstVersionError" role="alert" class="mt-2 small" style="color: var(--danger)">{{ firstVersionError }}</p>
      <template #footer>
        <el-button data-testid="cancel-first-version" @click="firstVersionOpen = false">取消</el-button>
        <el-button type="primary" data-testid="confirm-first-version" @click="confirmFirstVersion">确认并保存</el-button>
      </template>
    </el-dialog>

    <ResumeHistoryDialog
      v-model="historyOpen"
      :restore-disabled="historyRestoreDisabled"
      :restore-hint="historyRestoreHint"
    />
    <el-dialog
      v-model="importDialogOpen"
      title="导入 PDF/Word 简历"
      width="min(520px, 92vw)"
      :close-on-click-modal="false"
      data-testid="import-dialog"
    >
      <p class="small muted">
        已选择文件：<strong class="break-all">{{ importFileName }}</strong>。本地提取并解析成功后才会创建新简历版本（默认名取文件名，可修改，成功后自动选中）；失败或取消不会更改任何现有数据。
      </p>
      <label for="import-version-name" class="mb-2 mt-4 field-label">版本名称</label>
      <el-input
        id="import-version-name"
        v-model="importVersionName"
        placeholder="例如：前端投递版"
        aria-label="版本名称"
        data-testid="import-version-name"
        @keyup.enter="confirmPdfDocxImport"
      />
      <el-checkbox v-model="importKeepSource" class="mt-4" data-testid="import-keep-source">
        保留源文件（默认不保存；保留后可查看、下载或单独删除，删除版本时一并删除）
      </el-checkbox>
      <p v-if="importError" role="alert" class="status-bar status-err mt-3" data-testid="import-error">
        {{ importError }}
      </p>
      <template #footer>
        <el-button data-testid="import-cancel" @click="cancelPdfDocxImport">取消</el-button>
        <el-button type="primary" data-testid="import-confirm" :loading="importBusy" @click="confirmPdfDocxImport">开始导入</el-button>
      </template>
    </el-dialog>
  </div>
</template>
