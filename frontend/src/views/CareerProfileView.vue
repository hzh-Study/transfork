<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useCareerProfileStore } from '../stores/careerProfile'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { listIdentityFields } from '../domain/identity-api'
import type { IdentityField } from '../domain/identity-api'
import { sectionLabels } from '../domain/resume'
import {
  generateResumeFromProfile,
  listCareerEntries,
  previewProfileGenerate,
} from '../domain/career-profile-api'
import type {
  CareerCandidate,
  CareerEntry,
  CareerEntryDeleteImpact,
  CareerEntryHistoryItem,
  CareerEntryStatus,
  CareerEntryType,
  ProfileGenerateManualAddition,
  ProfileGeneratePreview,
} from '../domain/career-profile-api'

const store = useCareerProfileStore()

const TYPE_OPTIONS: { value: CareerEntryType; label: string }[] = [
  { value: 'work_experience', label: '工作经历' },
  { value: 'project_experience', label: '项目经历' },
  { value: 'skill', label: '技能' },
  { value: 'certificate', label: '证书' },
  { value: 'award', label: '奖项荣誉' },
  { value: 'education', label: '教育培训' },
]

const STATUS_LABELS: Record<CareerEntryStatus, string> = {
  draft: '草稿',
  pending: '待确认',
  verified: '已核实',
}

const STATUS_TAG_TYPES: Record<CareerEntryStatus, string> = {
  draft: 'info',
  pending: 'warning',
  verified: 'success',
}

const filterType = ref<CareerEntryType | ''>('')
const filterStatus = ref<CareerEntryStatus | ''>('')
const filterTags = ref('')
const filterOrg = ref('')
const filterTimeFrom = ref('')
const filterTimeTo = ref('')
/** 筛选面板展开状态：默认展开（E2E 直接操作筛选控件），用户可手动收起让列表进首屏 */
const filterOpen = ref(true)
const searchQ = ref('')
const selectableOnly = ref(false)

const showCreate = ref(false)
const editing = ref<CareerEntry | null>(null)
const form = ref<emptyForm>(blankForm())
const duplicateHints = ref<{ id: number; title: string | null; org: string | null }[]>([])
const duplicateDialogOpen = ref(false)
const statusMessage = ref('')
const errorMessage = ref('')

const pendingDelete = ref<CareerEntry | null>(null)
const deleteDialogOpen = computed({
  get: () => pendingDelete.value !== null,
  set: (open: boolean) => {
    if (!open) {
      pendingDelete.value = null
      deleteImpact.value = null
    }
  },
})
const deleteImpact = ref<CareerEntryDeleteImpact | null>(null)
const impactLoading = ref(false)

const historyEntry = ref<CareerEntry | null>(null)
const historyDialogOpen = computed({
  get: () => historyEntry.value !== null,
  set: (open: boolean) => {
    if (!open) historyEntry.value = null
  },
})
const historyItems = ref<CareerEntryHistoryItem[]>([])
const historyLoading = ref(false)
const restoringId = ref<number | null>(null)

const batchMode = ref<'status' | 'add_tags' | 'remove_tags' | 'delete' | null>(null)
const batchStatus = ref<CareerEntryStatus>('pending')
const batchTags = ref('')
const batchPreview = ref<{ id: number; ok: boolean; error?: string; preview?: { title: string | null; status: string; active_references: number; history_count: number; sources_count: number } }[]>([])
const batchPreviewOpen = ref(false)
const selectedIds = ref<number[]>([])

type emptyForm = {
  entry_type: CareerEntryType
  title: string
  body: string
  time_start: string
  time_end: string
  org: string
  tags: string
  source_note: string
  evidence: string
}

function blankForm(): emptyForm {
  return {
    entry_type: 'work_experience',
    title: '',
    body: '',
    time_start: '',
    time_end: '',
    org: '',
    tags: '',
    source_note: '',
    evidence: '',
  }
}

function formFromEntry(entry: CareerEntry): emptyForm {
  return {
    entry_type: entry.entry_type,
    title: entry.title ?? '',
    body: entry.body ?? '',
    time_start: entry.time_start ?? '',
    time_end: entry.time_end ?? '',
    org: entry.org ?? '',
    tags: entry.tags.join('、'),
    source_note: entry.source_note ?? '',
    evidence: entry.evidence ?? '',
  }
}

function payloadFromForm() {
  const raw = form.value.tags
    .split(/[、,，\s]+/)
    .map((tag) => tag.trim())
    .filter(Boolean)
  return {
    entry_type: form.value.entry_type,
    title: form.value.title || null,
    body: form.value.body || null,
    time_start: form.value.time_start || null,
    time_end: form.value.time_end || null,
    org: form.value.org || null,
    tags: raw,
    source_note: form.value.source_note || null,
    evidence: form.value.evidence || null,
  }
}

const filteredCount = computed(() => store.entries.length)

async function applyFilters() {
  errorMessage.value = ''
  await store.load({
    entry_type: filterType.value || undefined,
    status: filterStatus.value || undefined,
    tags: filterTags.value.trim() || undefined,
    org: filterOrg.value.trim() || undefined,
    time_from: filterTimeFrom.value || undefined,
    time_to: filterTimeTo.value || undefined,
    q: searchQ.value.trim() || undefined,
    selectable_only: selectableOnly.value || undefined,
  })
  if (store.error) errorMessage.value = store.error
}

function openCreate() {
  form.value = blankForm()
  duplicateHints.value = []
  editing.value = null
  showCreate.value = true
}

function openEdit(entry: CareerEntry) {
  form.value = formFromEntry(entry)
  duplicateHints.value = []
  editing.value = entry
  showCreate.value = true
}

async function submitForm() {
  errorMessage.value = ''
  statusMessage.value = ''
  try {
    if (editing.value) {
      const result = await store.update(editing.value.id, payloadFromForm())
      statusMessage.value = result.changed.length
        ? `已保存（${result.changed.length} 项变更${result.marked_references ? '，引用方已标记来源已修改' : ''}）`
        : '内容没有变化。'
      showCreate.value = false
      editing.value = null
    } else {
      const result = await store.create(payloadFromForm())
      duplicateHints.value = result.duplicate_hints
      duplicateDialogOpen.value = result.duplicate_hints.length > 0
      statusMessage.value = '条目已创建（草稿）。'
      showCreate.value = false
      if (result.duplicate_hints.length) {
        statusMessage.value += ` 发现 ${result.duplicate_hints.length} 条疑似重复，可自行选择是否合并。`
      }
    }
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '保存失败。'
  }
}

async function changeStatus(entry: CareerEntry, status: CareerEntryStatus) {
  errorMessage.value = ''
  try {
    await store.setStatus(entry.id, status)
    statusMessage.value = `状态已改为「${STATUS_LABELS[status]}」。`
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '修改状态失败。'
  }
}

async function openDeleteImpact(entry: CareerEntry) {
  pendingDelete.value = entry
  deleteImpact.value = null
  impactLoading.value = true
  try {
    deleteImpact.value = await store.fetchDeleteImpact(entry.id)
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '读取删除影响失败。'
  } finally {
    impactLoading.value = false
  }
}

async function confirmDelete() {
  if (!pendingDelete.value) return
  errorMessage.value = ''
  try {
    const result = await store.remove(pendingDelete.value.id)
    statusMessage.value = `条目已删除${result.marked_references ? `，${result.marked_references} 个引用成品已标记来源已删除` : ''}。`
    pendingDelete.value = null
    deleteImpact.value = null
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '删除失败。'
  }
}

async function openHistory(entry: CareerEntry) {
  historyEntry.value = entry
  historyItems.value = []
  historyLoading.value = true
  try {
    historyItems.value = await store.history(entry.id)
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '读取修改历史失败。'
  } finally {
    historyLoading.value = false
  }
}

async function restoreHistory(historyId: number) {
  if (!historyEntry.value) return
  errorMessage.value = ''
  restoringId.value = historyId
  try {
    await store.restore(historyEntry.value.id, historyId)
    historyItems.value = await store.history(historyEntry.value.id)
    statusMessage.value = '已恢复到选定历史状态。'
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '恢复失败。'
  } finally {
    restoringId.value = null
  }
}

function toggleSelect(id: number) {
  if (selectedIds.value.includes(id)) {
    selectedIds.value = selectedIds.value.filter((item) => item !== id)
  } else {
    selectedIds.value = [...selectedIds.value, id]
  }
}

function toggleSelectAll() {
  selectedIds.value = selectedIds.value.length === store.entries.length ? [] : store.entries.map((item) => item.id)
}

async function runBatch(confirm: boolean) {
  if (!batchMode.value || selectedIds.value.length === 0) return
  errorMessage.value = ''
  try {
    const payload: Parameters<typeof store.batch>[0] = {
      action: batchMode.value,
      ids: selectedIds.value,
      confirm,
    }
    if (batchMode.value === 'status') payload.status = batchStatus.value
    if (batchMode.value === 'add_tags' || batchMode.value === 'remove_tags') {
      payload.tags = batchTags.value
        .split(/[、,，\s]+/)
        .map((tag) => tag.trim())
        .filter(Boolean)
      if (!payload.tags.length) {
        errorMessage.value = '请先输入要批量处理的标签。'
        return
      }
    }
    const result = await store.batch(payload)
    if (batchMode.value === 'delete' && !result.executed) {
      batchPreview.value = result.items
      batchPreviewOpen.value = true
      return
    }
    const failed = result.items.filter((item) => !item.ok)
    statusMessage.value = failed.length
      ? `批量操作完成：${result.items.length - failed.length} 项成功，${failed.length} 项失败。`
      : '批量操作完成。'
    batchMode.value = null
    batchPreviewOpen.value = false
    selectedIds.value = []
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '批量操作失败。'
  }
}

function referenceKindLabel(kind: string): string {
  if (kind === 'resume') return '简历版本'
  if (kind === 'generation_record') return '生成记录'
  return kind
}

onMounted(() => {
  void applyFilters()
  void store.loadCandidates()
})

// ---- 简历提取候选（工单 05）：按六类分组 + 未归类 ----

const groupedCandidates = computed(() =>
  [
    ...TYPE_OPTIONS.map((opt) => ({
      key: opt.value as string,
      label: opt.label,
      items: store.candidates.filter((c) => c.entry_type === opt.value),
    })),
    { key: 'unclassified', label: '未归类', items: store.candidates.filter((c) => c.entry_type === null) },
  ].filter((group) => group.items.length > 0),
)

async function runExtract() {
  errorMessage.value = ''
  statusMessage.value = ''
  try {
    const result = await store.extract()
    statusMessage.value = result.candidates.length
      ? `已从「${result.resume_name}」提取 ${result.candidates.length} 条候选，逐项核对后确认或放弃。`
      : `「${result.resume_name}」当前有效结构化内容中没有可提取的候选。`
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '提取候选失败。'
  }
}

async function patchCandidateFields(candidate: CareerCandidate, payload: Parameters<typeof store.patchCandidate>[1]) {
  errorMessage.value = ''
  try {
    await store.patchCandidate(candidate.id, payload)
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '保存候选失败。'
  }
}

function patchCandidateText(
  candidate: CareerCandidate,
  field: 'title' | 'body' | 'org' | 'time_start' | 'time_end',
  event: Event,
) {
  const value = (event.target as HTMLInputElement | HTMLTextAreaElement).value
  void patchCandidateFields(candidate, { [field]: value || null })
}

function patchCandidateTags(candidate: CareerCandidate, event: Event) {
  const value = (event.target as HTMLInputElement).value
  const tags = value
    .split(/[、,，\s]+/)
    .map((tag) => tag.trim())
    .filter(Boolean)
  void patchCandidateFields(candidate, { tags })
}

function onCandidateTypeChange(candidate: CareerCandidate, event: Event) {
  const value = (event.target as HTMLSelectElement).value
  if (value) void patchCandidateFields(candidate, { entry_type: value as CareerEntryType })
}

async function confirmCandidate(candidate: CareerCandidate) {
  errorMessage.value = ''
  statusMessage.value = ''
  try {
    const entry = await store.confirmCandidate(candidate.id)
    statusMessage.value = `候选已确认为档案条目（${STATUS_LABELS[entry.status]}）。`
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '确认候选失败。'
  }
}

async function discardCandidate(candidate: CareerCandidate) {
  errorMessage.value = ''
  statusMessage.value = ''
  try {
    await store.discardCandidate(candidate.id)
    statusMessage.value = '候选已放弃，未保存为档案条目。'
  } catch (cause) {
    errorMessage.value = cause instanceof Error ? cause.message : '放弃候选失败。'
  }
}

// ---- 从档案生成简历（工单 06：确定性选材与拼装，不调用模型） ----

const showGenerate = ref(false)
const generatePreviewLoading = ref(false)
const generateSubmitting = ref(false)
const generateError = ref('')
const generateName = ref('')
const generateMode = ref<'generic' | 'targeted'>('generic')
const generatePosition = ref('')
const generateJd = ref('')
const generateCompany = ref('')
const verifiedEntries = ref<CareerEntry[]>([])
const identityFields = ref<IdentityField[]>([])
// 选择顺序即模块内条目顺序
const generateSelectedIds = ref<number[]>([])
const generateOverrides = ref<Record<number, string>>({})
const generateIdentityIds = ref<number[]>([])
const manualText = ref('')
const manualModule = ref<string>('')
const manualAdditions = ref<ProfileGenerateManualAddition[]>([])
const generatePreview = ref<ProfileGeneratePreview | null>(null)

const MODULE_OPTIONS: { value: string; label: string }[] = [
  { value: '', label: '自动（按档案主类型）' },
  ...(Object.entries(sectionLabels) as [string, string][]).map(([value, label]) => ({ value, label })),
]

const MANUAL_MODULE_OPTIONS: { value: string; label: string }[] = [
  { value: '', label: '不归模块（未识别内容）' },
  ...(Object.entries(sectionLabels) as [string, string][]).map(([value, label]) => ({ value, label })),
]

const generateSelectedEntries = computed(() =>
  generateSelectedIds.value
    .map((id) => verifiedEntries.value.find((entry) => entry.id === id))
    .filter((entry): entry is CareerEntry => Boolean(entry)),
)

function generateErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : '请求失败，请稍后重试。'
}

async function openGenerate() {
  generateError.value = ''
  generatePreview.value = null
  showGenerate.value = true
  try {
    verifiedEntries.value = await listCareerEntries({ selectable_only: true })
    identityFields.value = await listIdentityFields()
  } catch (error) {
    generateError.value = generateErrorMessage(error)
  }
}

function toggleGenerateEntry(id: number) {
  const index = generateSelectedIds.value.indexOf(id)
  if (index >= 0) {
    generateSelectedIds.value.splice(index, 1)
    const next = { ...generateOverrides.value }
    delete next[id]
    generateOverrides.value = next
  } else {
    generateSelectedIds.value.push(id)
  }
  generatePreview.value = null
}

function moveGenerateEntry(id: number, delta: -1 | 1) {
  const index = generateSelectedIds.value.indexOf(id)
  const target = index + delta
  if (index < 0 || target < 0 || target >= generateSelectedIds.value.length) return
  const ids = [...generateSelectedIds.value]
  const [moved] = ids.splice(index, 1)
  ids.splice(target, 0, moved)
  generateSelectedIds.value = ids
  generatePreview.value = null
}

function toggleGenerateIdentity(id: number) {
  const index = generateIdentityIds.value.indexOf(id)
  if (index >= 0) generateIdentityIds.value.splice(index, 1)
  else generateIdentityIds.value.push(id)
  generatePreview.value = null
}

function setGenerateOverride(id: number, module: string) {
  if (module) generateOverrides.value = { ...generateOverrides.value, [id]: module }
  else {
    const next = { ...generateOverrides.value }
    delete next[id]
    generateOverrides.value = next
  }
  generatePreview.value = null
}

function onOverrideChange(entryId: number, event: Event) {
  setGenerateOverride(entryId, (event.target as HTMLSelectElement).value)
}

function moduleLabel(module: string | null): string {
  if (!module) return '未识别内容'
  return (sectionLabels as Record<string, string>)[module] ?? module
}

function addManualAddition() {
  const text = manualText.value.trim()
  if (!text) {
    generateError.value = '手动添加内容不能为空。'
    return
  }
  manualAdditions.value = [...manualAdditions.value, { module: manualModule.value || null, text }]
  manualText.value = ''
  generateError.value = ''
  generatePreview.value = null
}

function removeManualAddition(index: number) {
  manualAdditions.value = manualAdditions.value.filter((_, i) => i !== index)
  generatePreview.value = null
}

function buildGeneratePayload() {
  const module_overrides: Record<string, string> = {}
  for (const [id, module] of Object.entries(generateOverrides.value)) {
    if (module) module_overrides[id] = module
  }
  return {
    entry_ids: [...generateSelectedIds.value],
    identity_field_ids: [...generateIdentityIds.value],
    module_overrides,
    manual_additions: manualAdditions.value.map((item) => ({ ...item })),
    job_target:
      generateMode.value === 'targeted'
        ? {
            position_name: generatePosition.value.trim() || null,
            jd: generateJd.value,
            company: generateCompany.value.trim() || null,
          }
        : null,
  }
}

async function runGeneratePreview() {
  generateError.value = ''
  if (generateSelectedIds.value.length === 0) {
    generateError.value = '未选择任何已核实的职业档案条目，无法预览。'
    generatePreview.value = null
    return
  }
  generatePreviewLoading.value = true
  try {
    generatePreview.value = await previewProfileGenerate(buildGeneratePayload())
  } catch (error) {
    generatePreview.value = null
    generateError.value = generateErrorMessage(error)
  } finally {
    generatePreviewLoading.value = false
  }
}

async function runGenerate() {
  generateError.value = ''
  if (generateSelectedIds.value.length === 0) {
    generateError.value = '未选择任何已核实的职业档案条目，未创建简历。'
    return
  }
  const name = generateName.value.trim()
  if (!name) {
    generateError.value = '请填写新简历名称。'
    return
  }
  if (generateMode.value === 'targeted' && !generateJd.value.trim()) {
    generateError.value = '定向生成需要填写职位描述（JD）。'
    return
  }
  generateSubmitting.value = true
  try {
    const result = await generateResumeFromProfile({ ...buildGeneratePayload(), name })
    const suffix = result.job_target ? `，岗位目标「${result.job_target.position_name}」已创建` : ''
    statusMessage.value = `已生成简历版本「${result.version.name}」${suffix}`
    showGenerate.value = false
    generatePreview.value = null
    await useResumeVersionsStore().load()
  } catch (error) {
    generateError.value = generateErrorMessage(error)
  } finally {
    generateSubmitting.value = false
  }
}
</script>

<template>
  <div class="stack" data-od-id="page-career-profile">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / CAREER PROFILE</div>
      <h1>职业档案</h1>
      <p class="page-lead">把散落在简历里的职业事实沉淀为可复用、可核实的档案条目；生成简历、面试准备与求职文档都从这里取材。</p>
      <div class="head-actions">
        <el-button
          data-testid="career-extract-button"
          :loading="store.extractLoading"
          @click="runExtract"
        >
          从简历提取候选
        </el-button>
        <el-button data-testid="career-generate-button" @click="openGenerate">生成简历</el-button>
        <el-button data-testid="career-create-button" type="primary" @click="openCreate">新建条目</el-button>
        <el-button
          data-testid="career-batch-button"
          :disabled="selectedIds.length === 0"
          @click="batchMode = batchMode ? null : 'status'"
        >
          批量操作（{{ selectedIds.length }}）
        </el-button>
      </div>
    </header>

    <div v-if="statusMessage" class="status-bar status-ok" data-testid="career-status-message" role="status">
      {{ statusMessage }}
    </div>
    <div v-if="errorMessage" class="status-bar status-err" data-testid="career-error-message" role="alert">
      {{ errorMessage }}
    </div>

    <!-- 筛选与搜索 -->
    <section class="panel" data-testid="career-filter-panel">
      <div class="panel-head">
        <h2>筛选</h2>
        <el-button
          size="small"
          text
          data-testid="career-filter-toggle"
          :aria-expanded="filterOpen"
          @click="filterOpen = !filterOpen"
        >
          {{ filterOpen ? '收起' : '展开' }}
        </el-button>
      </div>
      <div v-show="filterOpen" class="panel-body">
        <div class="grid-4">
          <label class="field">
            <span class="field-label">类型</span>
            <select
              v-model="filterType"
              class="select"
              data-testid="career-filter-type"
              @change="applyFilters"
            >
              <option value="">全部</option>
              <option v-for="opt in TYPE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </select>
          </label>
          <label class="field">
            <span class="field-label">状态</span>
            <select
              v-model="filterStatus"
              class="select"
              data-testid="career-filter-status"
              @change="applyFilters"
            >
              <option value="">全部</option>
              <option value="draft">草稿</option>
              <option value="pending">待确认</option>
              <option value="verified">已核实</option>
            </select>
          </label>
          <label class="field">
            <span class="field-label">标签（逗号分隔，需全部命中）</span>
            <input
              v-model="filterTags"
              type="text"
              class="input"
              placeholder="后端、架构"
              data-testid="career-filter-tags"
              @keyup.enter="applyFilters"
            />
          </label>
          <label class="field">
            <span class="field-label">组织/学校</span>
            <input
              v-model="filterOrg"
              type="text"
              class="input"
              placeholder="包含匹配"
              data-testid="career-filter-org"
              @keyup.enter="applyFilters"
            />
          </label>
          <label class="field">
            <span class="field-label">起始时间不早于</span>
            <input
              v-model="filterTimeFrom"
              type="month"
              class="input"
              data-testid="career-filter-time-from"
              @change="applyFilters"
            />
          </label>
          <label class="field">
            <span class="field-label">结束时间不晚于</span>
            <input
              v-model="filterTimeTo"
              type="month"
              class="input"
              data-testid="career-filter-time-to"
              @change="applyFilters"
            />
          </label>
        </div>
        <div class="row mt-3">
          <label class="field grow" style="min-width: 220px">
            <span class="field-label">搜索</span>
            <input
              v-model="searchQ"
              type="search"
              class="input"
              placeholder="标题/正文/组织/标签…"
              data-testid="career-search-input"
              @keyup.enter="applyFilters"
            />
          </label>
          <label class="check">
            <input
              v-model="selectableOnly"
              type="checkbox"
              data-testid="career-filter-selectable"
              @change="applyFilters"
            />
            <span>仅已核实（可供生成选择）</span>
          </label>
          <el-button size="small" data-testid="career-filter-apply" @click="applyFilters">应用筛选</el-button>
        </div>
      </div>
    </section>

    <!-- 批量操作条 -->
    <section v-if="batchMode" class="panel" data-testid="career-batch-panel">
      <div class="panel-body">
        <div class="row">
          <span class="small dim">已选 {{ selectedIds.length }} 项</span>
          <select
            v-model="batchMode"
            class="select"
            style="width: auto"
            data-testid="career-batch-action"
          >
            <option value="status">批量改状态</option>
            <option value="add_tags">批量加标签</option>
            <option value="remove_tags">批量减标签</option>
            <option value="delete">批量删除</option>
          </select>
          <select
            v-if="batchMode === 'status'"
            v-model="batchStatus"
            class="select"
            style="width: auto"
            data-testid="career-batch-status"
          >
            <option value="draft">草稿</option>
            <option value="pending">待确认</option>
            <option value="verified">已核实</option>
          </select>
          <input
            v-if="batchMode === 'add_tags' || batchMode === 'remove_tags'"
            v-model="batchTags"
            type="text"
            class="input"
            style="width: auto"
            placeholder="标签，逗号分隔"
            data-testid="career-batch-tags"
          />
          <el-button
            size="small"
            type="primary"
            data-testid="career-batch-run"
            @click="runBatch(batchMode !== 'delete')"
          >
            {{ batchMode === 'delete' ? '预览影响' : '执行' }}
          </el-button>
          <el-button size="small" data-testid="career-batch-cancel" @click="batchMode = null">取消</el-button>
          <span class="xs muted">批量操作不改写条目正文。</span>
        </div>
      </div>
    </section>

    <!-- 批量删除逐项影响预览 -->
    <section v-if="batchPreviewOpen" class="panel" data-testid="career-batch-preview">
      <div class="panel-head"><h2>批量删除影响预览（逐项）</h2></div>
      <div class="panel-body stack-sm">
        <ul class="bullets">
          <li v-for="item in batchPreview" :key="item.id" :data-testid="`career-batch-preview-${item.id}`">
            <template v-if="item.ok && item.preview">
              「{{ item.preview.title ?? '（无标题）' }}」（{{ item.preview.status }}）：
              引用成品 {{ item.preview.active_references }} 个、历史 {{ item.preview.history_count }} 条、来源
              {{ item.preview.sources_count }} 个
            </template>
            <template v-else>{{ item.error ?? '无法预览' }}</template>
          </li>
        </ul>
        <div class="row">
          <el-button
            size="small"
            type="danger"
            data-testid="career-batch-confirm-delete"
            @click="runBatch(true)"
          >
            确认删除
          </el-button>
          <el-button size="small" data-testid="career-batch-preview-cancel" @click="batchPreviewOpen = false">
            取消
          </el-button>
        </div>
      </div>
    </section>

    <!-- 提取候选批次（工单 05）：未确认候选只在此暂存，不进档案条目列表 -->
    <section
      v-if="store.candidates.length > 0"
      class="panel"
      data-testid="career-candidates-panel"
    >
      <div class="panel-head">
        <h2>提取候选（<span data-testid="career-candidate-count">{{ store.candidates.length }}</span>）</h2>
        <span class="xs muted">来源：{{ store.extractResumeName || '当前简历' }}</span>
      </div>
      <div class="panel-body stack">
        <p class="xs muted">
          确认前不保存为档案条目；结构化来源确认后为待确认，未识别内容确认后为草稿，均需再手动标为已核实。
        </p>
        <div
          v-for="group in groupedCandidates"
          :key="group.key"
          class="mb-4"
          :data-testid="`candidate-group-${group.key}`"
        >
          <div
            class="field-label mb-2"
            :data-testid="`candidate-group-label-${group.key}`"
          >
            {{ group.label }}（{{ group.items.length }}）
          </div>
          <ul class="stack-sm">
            <li
              v-for="c in group.items"
              :key="c.id"
              class="panel-inner"
              :data-testid="`candidate-item-${c.id}`"
            >
              <div class="row-between mb-2">
                <div class="row">
                  <select
                    class="select"
                    style="width: auto"
                    :value="c.entry_type ?? ''"
                    :data-testid="`candidate-type-${c.id}`"
                    @change="onCandidateTypeChange(c, $event)"
                  >
                    <option v-if="!c.entry_type" value="">选择主类型</option>
                    <option v-for="opt in TYPE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
                  </select>
                  <span
                    class="tag"
                    :class="c.origin === 'unrecognized' ? 'tag-warn' : 'tag-info'"
                    :data-testid="`candidate-origin-${c.id}`"
                  >
                    {{ c.origin === 'unrecognized' ? '未识别内容' : '结构化内容' }}
                  </span>
                </div>
                <div class="row">
                  <el-button
                    size="small"
                    :data-testid="`candidate-discard-${c.id}`"
                    @click="discardCandidate(c)"
                  >
                    放弃
                  </el-button>
                  <el-button
                    size="small"
                    type="primary"
                    :disabled="!c.entry_type"
                    :data-testid="`candidate-confirm-${c.id}`"
                    @click="confirmCandidate(c)"
                  >
                    确认
                  </el-button>
                </div>
              </div>
              <div class="grid-2">
                <input
                  :value="c.title ?? ''"
                  type="text"
                  placeholder="标题"
                  class="input"
                  :data-testid="`candidate-title-${c.id}`"
                  @change="patchCandidateText(c, 'title', $event)"
                />
                <input
                  :value="c.org ?? ''"
                  type="text"
                  placeholder="组织或学校"
                  class="input"
                  :data-testid="`candidate-org-${c.id}`"
                  @change="patchCandidateText(c, 'org', $event)"
                />
                <input
                  :value="c.time_start ?? ''"
                  type="month"
                  placeholder="开始时间"
                  class="input"
                  :data-testid="`candidate-time-start-${c.id}`"
                  @change="patchCandidateText(c, 'time_start', $event)"
                />
                <input
                  :value="c.time_end ?? ''"
                  type="month"
                  placeholder="结束时间"
                  class="input"
                  :data-testid="`candidate-time-end-${c.id}`"
                  @change="patchCandidateText(c, 'time_end', $event)"
                />
                <input
                  :value="c.tags.join('、')"
                  type="text"
                  placeholder="标签（顿号分隔）"
                  class="input"
                  style="grid-column: 1 / -1"
                  :data-testid="`candidate-tags-${c.id}`"
                  @change="patchCandidateTags(c, $event)"
                />
              </div>
              <textarea
                :value="c.body ?? ''"
                rows="2"
                placeholder="正文"
                class="textarea mt-2"
                :data-testid="`candidate-body-${c.id}`"
                @change="patchCandidateText(c, 'body', $event)"
              ></textarea>
              <div class="row-between mt-2">
                <span class="xs muted" :data-testid="`candidate-source-${c.id}`">
                  {{ (c.source_text || '').split('\n')[0] }}
                </span>
              </div>
            </li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 条目列表 -->
    <div class="row-between">
      <span class="small muted" data-testid="career-count">共 {{ filteredCount }} 条</span>
      <el-button size="small" data-testid="career-select-all" @click="toggleSelectAll">
        {{ selectedIds.length === store.entries.length && store.entries.length > 0 ? '取消全选' : '全选' }}
      </el-button>
    </div>

    <div v-if="store.loading" class="center small muted mt-4 mb-4" data-testid="career-loading">
      加载中…
    </div>
    <div
      v-else-if="store.entries.length === 0"
      class="empty"
      data-testid="career-empty"
    >
      暂无档案条目，点击「新建条目」开始积累职业事实。
    </div>

    <ul v-else>
      <li
        v-for="entry in store.entries"
        :key="entry.id"
        class="list-row"
        :data-testid="`career-entry-${entry.id}`"
      >
        <div class="grow">
          <div class="list-title">
            <input
              type="checkbox"
              :checked="selectedIds.includes(entry.id)"
              :aria-label="`选择条目 ${entry.title ?? entry.id}`"
              :data-testid="`career-entry-select-${entry.id}`"
              @change="toggleSelect(entry.id)"
            />
            <span :data-testid="`career-entry-title-${entry.id}`">
              {{ entry.title || '（无标题）' }}
            </span>
            <span
              class="tag tag-noicon"
              :data-testid="`career-entry-type-${entry.id}`"
            >
              {{ TYPE_OPTIONS.find((opt) => opt.value === entry.entry_type)?.label ?? entry.entry_type }}
            </span>
            <span
              class="tag"
              :class="
                STATUS_TAG_TYPES[entry.status] === 'success'
                  ? 'tag-ok'
                  : STATUS_TAG_TYPES[entry.status] === 'warning'
                    ? 'tag-warn'
                    : 'tag-info'
              "
              :data-testid="`career-entry-status-${entry.id}`"
            >
              {{ STATUS_LABELS[entry.status] }}
            </span>
            <span
              v-if="entry.selectable"
              class="tag tag-accent"
              :data-testid="`career-entry-selectable-${entry.id}`"
            >
              可供生成选择
            </span>
          </div>
          <div
            v-if="entry.org || entry.time_start || entry.time_end"
            class="list-meta"
          >
            <template v-if="entry.org">{{ entry.org }}</template>
            <template v-if="entry.org && (entry.time_start || entry.time_end)"> · </template>
            <template v-if="entry.time_start || entry.time_end">
              {{ entry.time_start ?? '…' }} ~ {{ entry.time_end ?? '…' }}
            </template>
          </div>
          <p
            v-if="entry.body"
            class="small dim mt-2"
            style="white-space: pre-wrap"
            :data-testid="`career-entry-body-${entry.id}`"
          >
            {{ entry.body }}
          </p>
          <div class="row mt-2">
            <span
              v-for="tag in entry.tags"
              :key="tag"
              class="tag tag-noicon"
              :data-testid="`career-entry-tag-${entry.id}-${tag}`"
            >
              {{ tag }}
            </span>
          </div>
          <p v-if="entry.evidence" class="xs muted mt-2">证据：{{ entry.evidence }}</p>
          <p v-if="entry.source_note" class="xs muted mt-2">来源说明：{{ entry.source_note }}</p>
          <div
            v-if="entry.sources && entry.sources.length"
            class="mt-2"
            style="display: grid; gap: 2px"
          >
            <p
              v-for="source in entry.sources"
              :key="source.id"
              class="xs muted"
              :data-testid="`career-entry-source-${entry.id}-${source.id}`"
            >
              来源简历：{{ source.source_name ?? `#${source.resume_id}` }}
              <template v-if="source.source_status === 'deleted'">（来源已删除）</template>
              <template v-else>（有效）</template>
              <template v-if="source.note"> · {{ source.note }}</template>
            </p>
          </div>
        </div>
        <div class="list-actions">
          <el-button
            size="small"
            :aria-label="`编辑${entry.title ?? entry.id}`"
            :data-testid="`career-entry-edit-${entry.id}`"
            @click="openEdit(entry)"
          >
            编辑
          </el-button>
          <el-button
            size="small"
            :disabled="entry.status === 'verified'"
            :data-testid="`career-entry-to-pending-${entry.id}`"
            @click="changeStatus(entry, 'pending')"
          >
            转待确认
          </el-button>
          <el-button
            size="small"
            type="success"
            plain
            :disabled="entry.status === 'verified'"
            :data-testid="`career-entry-verify-${entry.id}`"
            @click="changeStatus(entry, 'verified')"
          >
            标记已核实
          </el-button>
          <el-button
            size="small"
            :data-testid="`career-entry-history-${entry.id}`"
            @click="openHistory(entry)"
          >
            历史
          </el-button>
          <el-button
            size="small"
            type="danger"
            plain
            :aria-label="`删除${entry.title ?? entry.id}`"
            :data-testid="`career-entry-delete-${entry.id}`"
            @click="openDeleteImpact(entry)"
          >
            删除
          </el-button>
        </div>
      </li>
    </ul>

    <!-- 新建/编辑对话框 -->
    <el-dialog
      v-model="showCreate"
      :title="editing ? '编辑档案条目' : '新建档案条目'"
      width="640px"
      data-testid="career-form-dialog"
    >
      <form class="stack-sm" data-testid="career-form" @submit.prevent="submitForm">
        <label class="field">
          <span class="field-label">主类型（六种固定）</span>
          <select
            v-model="form.entry_type"
            class="select"
            data-testid="career-form-type"
          >
            <option v-for="opt in TYPE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">标题</span>
          <input
            v-model="form.title"
            type="text"
            class="input"
            data-testid="career-form-title"
          />
        </label>
        <label class="field">
          <span class="field-label">正文</span>
          <textarea
            v-model="form.body"
            rows="4"
            class="textarea"
            data-testid="career-form-body"
          />
        </label>
        <div class="grid-2">
          <label class="field">
            <span class="field-label">开始时间</span>
            <input
              v-model="form.time_start"
              type="month"
              class="input"
              data-testid="career-form-time-start"
            />
          </label>
          <label class="field">
            <span class="field-label">结束时间</span>
            <input
              v-model="form.time_end"
              type="month"
              class="input"
              data-testid="career-form-time-end"
            />
          </label>
        </div>
        <label class="field">
          <span class="field-label">组织/学校</span>
          <input
            v-model="form.org"
            type="text"
            class="input"
            data-testid="career-form-org"
          />
        </label>
        <label class="field">
          <span class="field-label">标签（顿号或逗号分隔）</span>
          <input
            v-model="form.tags"
            type="text"
            class="input"
            placeholder="后端、架构"
            data-testid="career-form-tags"
          />
        </label>
        <label class="field">
          <span class="field-label">来源说明</span>
          <input
            v-model="form.source_note"
            type="text"
            class="input"
            data-testid="career-form-source-note"
          />
        </label>
        <label class="field">
          <span class="field-label">文字证据（指标口径、成果依据、链接或材料位置）</span>
          <textarea
            v-model="form.evidence"
            rows="2"
            class="textarea"
            data-testid="career-form-evidence"
          />
        </label>
        <p v-if="editing" class="xs muted">
          编辑已核实条目会自动回到「待确认」，需重新核实。
        </p>
      </form>
      <template #footer>
        <el-button data-testid="career-form-cancel" @click="showCreate = false">取消</el-button>
        <el-button type="primary" data-testid="career-form-submit" @click="submitForm">
          {{ editing ? '保存' : '创建' }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 疑似重复提示 -->
    <el-dialog v-model="duplicateDialogOpen" title="疑似重复提示" width="480px" data-testid="career-duplicate-dialog">
      <p class="small dim mb-2">以下条目与新建条目相似。系统不会自动合并，是否合并由你决定。</p>
      <ul class="stack-sm" style="gap: 4px">
        <li
          v-for="hint in duplicateHints"
          :key="hint.id"
          class="small dim"
          :data-testid="`career-duplicate-hint-${hint.id}`"
        >
          #{{ hint.id }} {{ hint.title ?? '（无标题）' }} {{ hint.org ?? '' }}
        </li>
      </ul>
      <template #footer>
        <el-button data-testid="career-duplicate-close" @click="duplicateDialogOpen = false">知道了</el-button>
      </template>
    </el-dialog>

    <!-- 删除影响预览 -->
    <el-dialog
      v-model="deleteDialogOpen"
      title="删除影响预览"
      width="560px"
      data-testid="career-delete-dialog"
    >
      <div v-if="impactLoading" class="small muted" data-testid="career-delete-impact-loading">
        正在读取引用影响…
      </div>
      <div v-else-if="deleteImpact" class="stack-sm small dim">
        <p>
          即将删除条目「{{ deleteImpact.entry.title ?? '（无标题）' }}」及其 {{ deleteImpact.history_count }}
          条修改历史、{{ deleteImpact.sources.length }} 个来源关系。
        </p>
        <div>
          <p class="field-label mb-2">引用它的简历版本与生成记录：</p>
          <p
            v-if="deleteImpact.references.length === 0"
            data-testid="career-delete-no-references"
            class="muted"
          >
            暂无引用。
          </p>
          <ul v-else class="bullets">
            <li
              v-for="reference in deleteImpact.references"
              :key="reference.id"
              :data-testid="`career-delete-reference-${reference.id}`"
            >
              {{ referenceKindLabel(reference.ref_kind) }}：{{ reference.ref_label ?? reference.ref_id }}
              <span class="xs muted">（{{ reference.ref_status }}）</span>
            </li>
          </ul>
        </div>
        <p class="xs muted">
          删除后：条目、历史与证据一并删除；已生成的简历与记录快照保留，并标记「来源已删除」。
        </p>
      </div>
      <template #footer>
        <el-button data-testid="career-delete-cancel" @click="pendingDelete = null">取消</el-button>
        <el-button
          type="danger"
          data-testid="career-delete-confirm"
          :disabled="impactLoading || !deleteImpact"
          @click="confirmDelete"
        >
          确认删除
        </el-button>
      </template>
    </el-dialog>

    <!-- 修改历史 -->
    <el-dialog
      v-model="historyDialogOpen"
      :title="`修改历史：${historyEntry?.title ?? '（无标题）'}`"
      width="560px"
      data-testid="career-history-dialog"
    >
      <div v-if="historyLoading" class="small muted">加载中…</div>
      <ul v-else>
        <li
          v-for="item in historyItems"
          :key="item.id"
          class="list-row"
          :data-testid="`career-history-item-${item.id}`"
        >
          <div class="grow">
            <p class="small dim">{{ item.summary }}</p>
            <p class="xs muted mt-2">{{ item.created_at }}</p>
          </div>
          <div class="list-actions">
            <el-button
              size="small"
              :data-testid="`career-history-restore-${item.id}`"
              :loading="restoringId === item.id"
              @click="restoreHistory(item.id)"
            >
              恢复此状态
            </el-button>
          </div>
        </li>
      </ul>
      <template #footer>
        <el-button data-testid="career-history-close" @click="historyEntry = null">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 从档案生成简历（工单 06）：选择 → 预览 → 生成；预览只读草稿，不改档案 -->
    <el-dialog
      v-model="showGenerate"
      title="从档案生成简历"
      width="820px"
      data-testid="career-generate-dialog"
      :close-on-click-modal="false"
    >
      <div
        v-if="generateError"
        class="status-bar status-err"
        data-testid="generate-error-message"
        role="alert"
      >
        {{ generateError }}
      </div>

      <!-- 选择已核实条目（选择顺序 = 模块内顺序） -->
      <section class="mb-4" data-testid="generate-entries-panel">
        <p class="field-label mb-2">选择已核实档案条目（勾选顺序即条目顺序）</p>
        <p v-if="verifiedEntries.length === 0" class="small muted" data-testid="generate-no-entries">
          没有已核实的职业档案条目，请先确认条目后再生成。
        </p>
        <ul>
          <li
            v-for="entry in verifiedEntries"
            :key="entry.id"
            class="list-row"
            :data-testid="`generate-entry-row-${entry.id}`"
          >
            <label class="check">
              <input
                type="checkbox"
                :data-testid="`generate-entry-check-${entry.id}`"
                :checked="generateSelectedIds.includes(entry.id)"
                @change="toggleGenerateEntry(entry.id)"
              />
              <span>
                {{ entry.title ?? '（无标题）' }}
                <span class="xs muted">
                  {{ TYPE_OPTIONS.find((opt) => opt.value === entry.entry_type)?.label ?? entry.entry_type }}
                  <template v-if="entry.org"> · {{ entry.org }}</template>
                </span>
              </span>
            </label>
          </li>
        </ul>

        <!-- 已选条目顺序与模块映射 -->
        <div v-if="generateSelectedEntries.length > 0" class="mt-4" data-testid="generate-selected-order">
          <p class="field-label mb-2">已选顺序与模块映射</p>
          <div
            v-for="(entry, index) in generateSelectedEntries"
            :key="entry.id"
            class="row"
            :data-testid="`generate-order-item-${entry.id}`"
          >
            <span class="xs muted" style="width: 24px; text-align: center">{{ index + 1 }}</span>
            <span class="small dim" style="flex: 1; min-width: 0">{{ entry.title ?? '（无标题）' }}</span>
            <select
              class="select"
              style="width: auto"
              :data-testid="`generate-module-override-${entry.id}`"
              :value="generateOverrides[entry.id] ?? ''"
              @change="onOverrideChange(entry.id, $event)"
            >
              <option v-for="opt in MODULE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </select>
            <el-button
              size="small"
              :data-testid="`generate-entry-up-${entry.id}`"
              :disabled="index === 0"
              @click="moveGenerateEntry(entry.id, -1)"
            >
              上移
            </el-button>
            <el-button
              size="small"
              :data-testid="`generate-entry-down-${entry.id}`"
              :disabled="index === generateSelectedEntries.length - 1"
              @click="moveGenerateEntry(entry.id, 1)"
            >
              下移
            </el-button>
            <el-button size="small" :data-testid="`generate-entry-remove-${entry.id}`" @click="toggleGenerateEntry(entry.id)">
              移除
            </el-button>
          </div>
        </div>
      </section>

      <!-- 身份字段按字段选择 -->
      <section class="mb-4" data-testid="generate-identity-panel">
        <p class="field-label mb-2">身份资料字段（未勾选不进入新简历）</p>
        <p v-if="identityFields.length === 0" class="small muted">暂无身份资料字段。</p>
        <div class="row" style="gap: 16px 24px">
          <label
            v-for="field in identityFields"
            :key="field.id"
            class="check"
            :data-testid="`generate-identity-item-${field.id}`"
          >
            <input
              type="checkbox"
              :data-testid="`generate-identity-check-${field.id}`"
              :checked="generateIdentityIds.includes(field.id)"
              @change="toggleGenerateIdentity(field.id)"
            />
            <span>{{ field.label }}：{{ field.value }}</span>
          </label>
        </div>
      </section>

      <!-- 手动添加（只属于本次新简历） -->
      <section class="mb-4" data-testid="generate-manual-panel">
        <p class="field-label mb-2">手动添加内容（不写回职业档案）</p>
        <div class="row">
          <select
            v-model="manualModule"
            class="select"
            style="width: auto"
            data-testid="generate-manual-module"
          >
            <option v-for="opt in MANUAL_MODULE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
          <input
            v-model="manualText"
            class="input"
            style="flex: 1 1 0; min-width: 0"
            placeholder="补充摘要或遗漏经历"
            data-testid="generate-manual-input"
            @keydown.enter.prevent="addManualAddition"
          />
          <el-button data-testid="generate-manual-add" @click="addManualAddition">添加</el-button>
        </div>
        <ul v-if="manualAdditions.length > 0" class="mt-3" style="display: grid; gap: 4px">
          <li
            v-for="(item, index) in manualAdditions"
            :key="index"
            class="row"
            :data-testid="`generate-manual-item-${index}`"
          >
            <span class="small dim" style="flex: 1; min-width: 0">{{ item.text }}</span>
            <el-button size="small" :data-testid="`generate-manual-remove-${index}`" @click="removeManualAddition(index)">
              移除
            </el-button>
          </li>
        </ul>
      </section>

      <!-- 通用 / 定向 -->
      <section class="mb-4" data-testid="generate-mode-panel">
        <p class="field-label mb-2">生成方式</p>
        <div class="row mb-2">
          <label class="row">
            <input
              type="radio"
              value="generic"
              v-model="generateMode"
              data-testid="generate-mode-generic"
            />
            <span class="small dim">通用生成（不绑定岗位目标）</span>
          </label>
          <label class="row">
            <input
              type="radio"
              value="targeted"
              v-model="generateMode"
              data-testid="generate-mode-targeted"
            />
            <span class="small dim">定向生成（创建岗位目标）</span>
          </label>
        </div>
        <div v-if="generateMode === 'targeted'" class="stack-sm" data-testid="generate-targeted-fields">
          <input
            v-model="generatePosition"
            class="input"
            placeholder="职位名称（可选，默认取 JD 首行）"
            data-testid="generate-position-input"
          />
          <textarea
            v-model="generateJd"
            class="textarea"
            rows="3"
            placeholder="职位描述（JD，必填）"
            data-testid="generate-jd-input"
          ></textarea>
          <input
            v-model="generateCompany"
            class="input"
            placeholder="公司名称（可选）"
            data-testid="generate-company-input"
          />
        </div>
      </section>

      <!-- 版本名称 -->
      <section class="mb-4">
        <p class="field-label mb-2">新简历名称</p>
        <input
          v-model="generateName"
          class="input"
          placeholder="例如：后端工程师投递版"
          data-testid="generate-name-input"
        />
      </section>

      <!-- 预览 -->
      <div class="row mb-3">
        <el-button
          data-testid="generate-preview-button"
          :loading="generatePreviewLoading"
          :disabled="generateSelectedIds.length === 0"
          @click="runGeneratePreview"
        >
          生成预览
        </el-button>
        <el-button
          data-testid="generate-submit-button"
          type="primary"
          :loading="generateSubmitting"
          @click="runGenerate"
        >
          生成简历
        </el-button>
      </div>

      <div
        v-if="generatePreview"
        class="panel-inner"
        style="max-height: 288px; overflow: auto"
        data-testid="generate-preview-panel"
      >
        <div v-if="generatePreview.job_target" class="xs muted mb-2" data-testid="generate-preview-target">
          岗位目标：{{ generatePreview.job_target.position_name }}
          <template v-if="generatePreview.job_target.company"> · {{ generatePreview.job_target.company }}</template>
        </div>
        <section
          v-for="module in generatePreview.modules"
          :key="module.type"
          class="mb-3"
          :data-testid="`generate-preview-module-${module.type}`"
        >
          <p class="field-label mb-2">{{ module.title }}</p>
          <pre class="pre cn">{{ module.entries.map((e) => e.text).join('\n\n') }}</pre>
        </section>
        <section v-if="generatePreview.unrecognized.length > 0" class="mb-3" data-testid="generate-preview-unrecognized">
          <p class="field-label mb-2">未识别内容</p>
          <pre class="pre cn">{{ generatePreview.unrecognized.join('\n\n') }}</pre>
        </section>
        <section class="mb-2" data-testid="generate-preview-mapping">
          <p class="field-label mb-2">模块映射与顺序</p>
          <ul class="bullets">
            <li v-for="item in generatePreview.mapping" :key="item.entry_id">
              {{ item.title ?? item.entry_id }} → {{ moduleLabel(item.module) }}
            </li>
          </ul>
          <p class="xs muted mt-2">模块顺序：{{ generatePreview.order.modules.join(' → ') }}</p>
        </section>
        <section v-if="generatePreview.identity_fields.length > 0" data-testid="generate-preview-identity">
          <p class="field-label mb-2">身份字段</p>
          <p class="xs muted">
            {{ generatePreview.identity_fields.map((f) => `${f.label}：${f.value}`).join('；') }}
          </p>
        </section>
        <section v-if="generatePreview.manual_additions.length > 0" class="mt-3" data-testid="generate-preview-manual">
          <p class="field-label mb-2">手动添加</p>
          <p class="xs muted">{{ generatePreview.manual_additions.map((m) => m.text).join('；') }}</p>
        </section>
      </div>

      <template #footer>
        <el-button data-testid="generate-close" @click="showGenerate = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>
