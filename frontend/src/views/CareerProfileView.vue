<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useCareerProfileStore } from '../stores/careerProfile'
import type {
  CareerCandidate,
  CareerEntry,
  CareerEntryDeleteImpact,
  CareerEntryHistoryItem,
  CareerEntryStatus,
  CareerEntryType,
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
</script>

<template>
  <div class="mx-auto max-w-6xl px-4 py-6">
    <div class="mb-4 flex flex-wrap items-center justify-between gap-3">
      <h1 class="text-xl font-semibold text-slate-800">职业档案</h1>
      <div class="flex items-center gap-2">
        <el-button
          data-testid="career-extract-button"
          :loading="store.extractLoading"
          @click="runExtract"
        >
          从简历提取候选
        </el-button>
        <el-button data-testid="career-create-button" type="primary" @click="openCreate">新建条目</el-button>
        <el-button
          data-testid="career-batch-button"
          :disabled="selectedIds.length === 0"
          @click="batchMode = batchMode ? null : 'status'"
        >
          批量操作（{{ selectedIds.length }}）
        </el-button>
      </div>
    </div>

    <div
      v-if="statusMessage"
      class="mb-3 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-800"
      data-testid="career-status-message"
      role="status"
    >
      {{ statusMessage }}
    </div>
    <div
      v-if="errorMessage"
      class="mb-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700"
      data-testid="career-error-message"
      role="alert"
    >
      {{ errorMessage }}
    </div>

    <!-- 筛选与搜索 -->
    <div class="mb-4 rounded-xl border border-slate-200 bg-white p-3" data-testid="career-filter-panel">
      <div class="flex flex-wrap items-end gap-3">
        <label class="flex flex-col gap-1 text-xs text-slate-500">
          类型
          <select
            v-model="filterType"
            class="h-9 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
            data-testid="career-filter-type"
            @change="applyFilters"
          >
            <option value="">全部</option>
            <option v-for="opt in TYPE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </label>
        <label class="flex flex-col gap-1 text-xs text-slate-500">
          状态
          <select
            v-model="filterStatus"
            class="h-9 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
            data-testid="career-filter-status"
            @change="applyFilters"
          >
            <option value="">全部</option>
            <option value="draft">草稿</option>
            <option value="pending">待确认</option>
            <option value="verified">已核实</option>
          </select>
        </label>
        <label class="flex flex-col gap-1 text-xs text-slate-500">
          标签（逗号分隔，需全部命中）
          <input
            v-model="filterTags"
            type="text"
            class="h-9 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
            placeholder="后端、架构"
            data-testid="career-filter-tags"
            @keyup.enter="applyFilters"
          />
        </label>
        <label class="flex flex-col gap-1 text-xs text-slate-500">
          组织/学校
          <input
            v-model="filterOrg"
            type="text"
            class="h-9 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
            placeholder="包含匹配"
            data-testid="career-filter-org"
            @keyup.enter="applyFilters"
          />
        </label>
        <label class="flex flex-col gap-1 text-xs text-slate-500">
          起始时间不早于
          <input
            v-model="filterTimeFrom"
            type="month"
            class="h-9 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
            data-testid="career-filter-time-from"
            @change="applyFilters"
          />
        </label>
        <label class="flex flex-col gap-1 text-xs text-slate-500">
          结束时间不晚于
          <input
            v-model="filterTimeTo"
            type="month"
            class="h-9 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
            data-testid="career-filter-time-to"
            @change="applyFilters"
          />
        </label>
        <label class="flex flex-col gap-1 text-xs text-slate-500">
          搜索
          <input
            v-model="searchQ"
            type="search"
            class="h-9 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
            placeholder="标题/正文/组织/标签…"
            data-testid="career-search-input"
            @keyup.enter="applyFilters"
          />
        </label>
        <label class="flex items-center gap-1 pb-2 text-sm text-slate-600">
          <input
            v-model="selectableOnly"
            type="checkbox"
            data-testid="career-filter-selectable"
            @change="applyFilters"
          />
          仅已核实（可供生成选择）
        </label>
        <el-button size="small" data-testid="career-filter-apply" @click="applyFilters">应用筛选</el-button>
      </div>
    </div>

    <!-- 批量操作条 -->
    <div
      v-if="batchMode"
      class="mb-4 rounded-xl border border-teal-200 bg-teal-50 p-3"
      data-testid="career-batch-panel"
    >
      <div class="flex flex-wrap items-center gap-3">
        <span class="text-sm text-slate-700">已选 {{ selectedIds.length }} 项</span>
        <select
          v-model="batchMode"
          class="h-9 rounded-md border border-slate-300 px-2 text-sm"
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
          class="h-9 rounded-md border border-slate-300 px-2 text-sm"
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
          class="h-9 rounded-md border border-slate-300 px-2 text-sm"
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
        <span class="text-xs text-slate-500">批量操作不改写条目正文。</span>
      </div>
    </div>

    <!-- 批量删除逐项影响预览 -->
    <div
      v-if="batchPreviewOpen"
      class="mb-4 rounded-xl border border-amber-300 bg-amber-50 p-3"
      data-testid="career-batch-preview"
    >
      <h2 class="mb-2 text-sm font-semibold text-amber-900">批量删除影响预览（逐项）</h2>
      <ul class="mb-2 space-y-1 text-sm text-amber-900">
        <li v-for="item in batchPreview" :key="item.id" :data-testid="`career-batch-preview-${item.id}`">
          <template v-if="item.ok && item.preview">
            「{{ item.preview.title ?? '（无标题）' }}」（{{ item.preview.status }}）：
            引用成品 {{ item.preview.active_references }} 个、历史 {{ item.preview.history_count }} 条、来源
            {{ item.preview.sources_count }} 个
          </template>
          <template v-else>{{ item.error ?? '无法预览' }}</template>
        </li>
      </ul>
      <div class="flex gap-2">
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

    <!-- 提取候选批次（工单 05）：未确认候选只在此暂存，不进档案条目列表 -->
    <div
      v-if="store.candidates.length > 0"
      class="mb-4 rounded-xl border border-slate-200 bg-white p-4"
      data-testid="career-candidates-panel"
    >
      <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div class="text-sm font-semibold text-slate-700">
          提取候选（<span data-testid="career-candidate-count">{{ store.candidates.length }}</span>）
          <span class="ml-2 font-normal text-slate-500">来源：{{ store.extractResumeName || '当前简历' }}</span>
        </div>
        <div class="text-xs text-slate-500">
          确认前不保存为档案条目；结构化来源确认后为待确认，未识别内容确认后为草稿，均需再手动标为已核实。
        </div>
      </div>
      <div
        v-for="group in groupedCandidates"
        :key="group.key"
        class="mb-4"
        :data-testid="`candidate-group-${group.key}`"
      >
        <div
          class="mb-2 text-xs font-semibold tracking-wide text-slate-500"
          :data-testid="`candidate-group-label-${group.key}`"
        >
          {{ group.label }}（{{ group.items.length }}）
        </div>
        <ul class="space-y-3">
          <li
            v-for="c in group.items"
            :key="c.id"
            class="rounded-lg border border-slate-200 p-3"
            :data-testid="`candidate-item-${c.id}`"
          >
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <select
                class="h-8 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
                :value="c.entry_type ?? ''"
                :data-testid="`candidate-type-${c.id}`"
                @change="onCandidateTypeChange(c, $event)"
              >
                <option v-if="!c.entry_type" value="">选择主类型</option>
                <option v-for="opt in TYPE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
              <span
                class="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600"
                :data-testid="`candidate-origin-${c.id}`"
              >
                {{ c.origin === 'unrecognized' ? '未识别内容' : '结构化内容' }}
              </span>
            </div>
            <div class="grid gap-2 md:grid-cols-2">
              <input
                :value="c.title ?? ''"
                type="text"
                placeholder="标题"
                class="h-8 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
                :data-testid="`candidate-title-${c.id}`"
                @change="patchCandidateText(c, 'title', $event)"
              />
              <input
                :value="c.org ?? ''"
                type="text"
                placeholder="组织或学校"
                class="h-8 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
                :data-testid="`candidate-org-${c.id}`"
                @change="patchCandidateText(c, 'org', $event)"
              />
              <input
                :value="c.time_start ?? ''"
                type="month"
                placeholder="开始时间"
                class="h-8 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
                :data-testid="`candidate-time-start-${c.id}`"
                @change="patchCandidateText(c, 'time_start', $event)"
              />
              <input
                :value="c.time_end ?? ''"
                type="month"
                placeholder="结束时间"
                class="h-8 rounded-md border border-slate-300 px-2 text-sm text-slate-700"
                :data-testid="`candidate-time-end-${c.id}`"
                @change="patchCandidateText(c, 'time_end', $event)"
              />
              <input
                :value="c.tags.join('、')"
                type="text"
                placeholder="标签（顿号分隔）"
                class="h-8 rounded-md border border-slate-300 px-2 text-sm text-slate-700 md:col-span-2"
                :data-testid="`candidate-tags-${c.id}`"
                @change="patchCandidateTags(c, $event)"
              />
            </div>
            <textarea
              :value="c.body ?? ''"
              rows="2"
              placeholder="正文"
              class="mt-2 w-full rounded-md border border-slate-300 px-2 py-1 text-sm text-slate-700"
              :data-testid="`candidate-body-${c.id}`"
              @change="patchCandidateText(c, 'body', $event)"
            ></textarea>
            <div class="mt-2 flex items-center justify-between gap-2">
              <span class="text-xs text-slate-400" :data-testid="`candidate-source-${c.id}`">
                {{ (c.source_text || '').split('\n')[0] }}
              </span>
              <div class="flex gap-2">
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
          </li>
        </ul>
      </div>
    </div>

    <!-- 条目列表 -->
    <div class="mb-2 flex items-center justify-between text-sm text-slate-500">
      <span data-testid="career-count">共 {{ filteredCount }} 条</span>
      <el-button size="small" data-testid="career-select-all" @click="toggleSelectAll">
        {{ selectedIds.length === store.entries.length && store.entries.length > 0 ? '取消全选' : '全选' }}
      </el-button>
    </div>

    <div v-if="store.loading" class="py-8 text-center text-sm text-slate-500" data-testid="career-loading">
      加载中…
    </div>
    <div
      v-else-if="store.entries.length === 0"
      class="rounded-xl border border-dashed border-slate-300 py-10 text-center text-sm text-slate-500"
      data-testid="career-empty"
    >
      暂无档案条目，点击「新建条目」开始积累职业事实。
    </div>

    <ul v-else class="space-y-3">
      <li
        v-for="entry in store.entries"
        :key="entry.id"
        class="rounded-xl border border-slate-200 bg-white p-4"
        :data-testid="`career-entry-${entry.id}`"
      >
        <div class="flex flex-wrap items-start justify-between gap-2">
          <div class="flex flex-wrap items-center gap-2">
            <input
              type="checkbox"
              :checked="selectedIds.includes(entry.id)"
              :aria-label="`选择条目 ${entry.title ?? entry.id}`"
              :data-testid="`career-entry-select-${entry.id}`"
              @change="toggleSelect(entry.id)"
            />
            <span
              class="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600"
              :data-testid="`career-entry-type-${entry.id}`"
            >
              {{ TYPE_OPTIONS.find((opt) => opt.value === entry.entry_type)?.label ?? entry.entry_type }}
            </span>
            <span
              class="rounded px-2 py-0.5 text-xs"
              :class="`el-tag--${STATUS_TAG_TYPES[entry.status]}`"
              :style="{
                backgroundColor: entry.status === 'verified' ? '#ecfdf5' : entry.status === 'pending' ? '#fffbeb' : '#eff6ff',
                color: entry.status === 'verified' ? '#047857' : entry.status === 'pending' ? '#b45309' : '#1d4ed8',
              }"
              :data-testid="`career-entry-status-${entry.id}`"
            >
              {{ STATUS_LABELS[entry.status] }}
            </span>
            <span
              v-if="entry.selectable"
              class="rounded bg-emerald-50 px-2 py-0.5 text-xs text-emerald-700"
              :data-testid="`career-entry-selectable-${entry.id}`"
            >
              可供生成选择
            </span>
            <span class="text-sm font-medium text-slate-800" :data-testid="`career-entry-title-${entry.id}`">
              {{ entry.title || '（无标题）' }}
            </span>
            <span v-if="entry.org" class="text-sm text-slate-500">{{ entry.org }}</span>
            <span v-if="entry.time_start || entry.time_end" class="text-xs text-slate-400">
              {{ entry.time_start ?? '…' }} ~ {{ entry.time_end ?? '…' }}
            </span>
          </div>
          <div class="flex flex-wrap gap-1">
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
        </div>
        <p v-if="entry.body" class="mt-2 whitespace-pre-wrap text-sm text-slate-600" :data-testid="`career-entry-body-${entry.id}`">
          {{ entry.body }}
        </p>
        <div class="mt-2 flex flex-wrap gap-1">
          <span
            v-for="tag in entry.tags"
            :key="tag"
            class="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600"
            :data-testid="`career-entry-tag-${entry.id}-${tag}`"
          >
            {{ tag }}
          </span>
        </div>
        <p v-if="entry.evidence" class="mt-1 text-xs text-slate-400">证据：{{ entry.evidence }}</p>
        <p v-if="entry.source_note" class="mt-1 text-xs text-slate-400">来源说明：{{ entry.source_note }}</p>
        <div v-if="entry.sources && entry.sources.length" class="mt-2 space-y-0.5">
          <p
            v-for="source in entry.sources"
            :key="source.id"
            class="text-xs text-slate-500"
            :data-testid="`career-entry-source-${entry.id}-${source.id}`"
          >
            来源简历：{{ source.source_name ?? `#${source.resume_id}` }}
            <template v-if="source.source_status === 'deleted'">（来源已删除）</template>
            <template v-else>（有效）</template>
            <template v-if="source.note"> · {{ source.note }}</template>
          </p>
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
      <form class="space-y-3" data-testid="career-form" @submit.prevent="submitForm">
        <label class="block text-sm text-slate-600">
          主类型（六种固定）
          <select
            v-model="form.entry_type"
            class="mt-1 h-9 w-full rounded-md border border-slate-300 px-2"
            data-testid="career-form-type"
          >
            <option v-for="opt in TYPE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </label>
        <label class="block text-sm text-slate-600">
          标题
          <input
            v-model="form.title"
            type="text"
            class="mt-1 h-9 w-full rounded-md border border-slate-300 px-2"
            data-testid="career-form-title"
          />
        </label>
        <label class="block text-sm text-slate-600">
          正文
          <textarea
            v-model="form.body"
            rows="4"
            class="mt-1 w-full rounded-md border border-slate-300 px-2 py-1"
            data-testid="career-form-body"
          />
        </label>
        <div class="flex gap-3">
          <label class="flex-1 text-sm text-slate-600">
            开始时间
            <input
              v-model="form.time_start"
              type="month"
              class="mt-1 h-9 w-full rounded-md border border-slate-300 px-2"
              data-testid="career-form-time-start"
            />
          </label>
          <label class="flex-1 text-sm text-slate-600">
            结束时间
            <input
              v-model="form.time_end"
              type="month"
              class="mt-1 h-9 w-full rounded-md border border-slate-300 px-2"
              data-testid="career-form-time-end"
            />
          </label>
        </div>
        <label class="block text-sm text-slate-600">
          组织/学校
          <input
            v-model="form.org"
            type="text"
            class="mt-1 h-9 w-full rounded-md border border-slate-300 px-2"
            data-testid="career-form-org"
          />
        </label>
        <label class="block text-sm text-slate-600">
          标签（顿号或逗号分隔）
          <input
            v-model="form.tags"
            type="text"
            class="mt-1 h-9 w-full rounded-md border border-slate-300 px-2"
            placeholder="后端、架构"
            data-testid="career-form-tags"
          />
        </label>
        <label class="block text-sm text-slate-600">
          来源说明
          <input
            v-model="form.source_note"
            type="text"
            class="mt-1 h-9 w-full rounded-md border border-slate-300 px-2"
            data-testid="career-form-source-note"
          />
        </label>
        <label class="block text-sm text-slate-600">
          文字证据（指标口径、成果依据、链接或材料位置）
          <textarea
            v-model="form.evidence"
            rows="2"
            class="mt-1 w-full rounded-md border border-slate-300 px-2 py-1"
            data-testid="career-form-evidence"
          />
        </label>
        <p v-if="editing" class="text-xs text-slate-400">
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
      <p class="mb-2 text-sm text-slate-600">以下条目与新建条目相似。系统不会自动合并，是否合并由你决定。</p>
      <ul class="space-y-1 text-sm">
        <li
          v-for="hint in duplicateHints"
          :key="hint.id"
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
      <div v-if="impactLoading" class="text-sm text-slate-500" data-testid="career-delete-impact-loading">
        正在读取引用影响…
      </div>
      <div v-else-if="deleteImpact" class="space-y-3 text-sm text-slate-700">
        <p>
          即将删除条目「{{ deleteImpact.entry.title ?? '（无标题）' }}」及其 {{ deleteImpact.history_count }}
          条修改历史、{{ deleteImpact.sources.length }} 个来源关系。
        </p>
        <div>
          <h3 class="mb-1 font-medium">引用它的简历版本与生成记录：</h3>
          <p
            v-if="deleteImpact.references.length === 0"
            data-testid="career-delete-no-references"
            class="text-slate-500"
          >
            暂无引用。
          </p>
          <ul v-else class="space-y-1">
            <li
              v-for="reference in deleteImpact.references"
              :key="reference.id"
              :data-testid="`career-delete-reference-${reference.id}`"
            >
              {{ referenceKindLabel(reference.ref_kind) }}：{{ reference.ref_label ?? reference.ref_id }}
              <span class="text-xs text-slate-400">（{{ reference.ref_status }}）</span>
            </li>
          </ul>
        </div>
        <p class="text-xs text-slate-500">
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
      <div v-if="historyLoading" class="text-sm text-slate-500">加载中…</div>
      <ul v-else class="space-y-2">
        <li
          v-for="item in historyItems"
          :key="item.id"
          class="flex items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2"
          :data-testid="`career-history-item-${item.id}`"
        >
          <div>
            <p class="text-sm text-slate-700">{{ item.summary }}</p>
            <p class="text-xs text-slate-400">{{ item.created_at }}</p>
          </div>
          <el-button
            size="small"
            :data-testid="`career-history-restore-${item.id}`"
            :loading="restoringId === item.id"
            @click="restoreHistory(item.id)"
          >
            恢复此状态
          </el-button>
        </li>
      </ul>
      <template #footer>
        <el-button data-testid="career-history-close" @click="historyEntry = null">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>
