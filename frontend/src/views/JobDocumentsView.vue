<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useResumeStore } from '../stores/resume'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { useJobTargetsStore } from '../stores/jobTargets'
import { listModelConfigs, confirmResumeOutbound } from '../domain/model-config-api'
import type { ModelConfig } from '../domain/model-config-api'
import { listIdentityFields } from '../domain/identity-api'
import type { IdentityField } from '../domain/identity-api'
import { listCareerEntries } from '../domain/career-profile-api'
import type { CareerEntry } from '../domain/career-profile-api'
import { listTemplates } from '../domain/templates-api'
import type { Template } from '../domain/templates-api'
import {
  cancelJobDocumentTask,
  createJobDocumentTask,
  deleteJobDocument,
  duplicateJobDocument,
  fetchJobDocumentExport,
  getJobDocument,
  jobDocumentEventsUrl,
  listJobDocuments,
  previewJobDocument,
  retryJobDocumentTask,
  restoreJobDocumentHistory,
  startJobDocumentTask,
  updateJobDocument,
  updateJobDocumentMarker,
} from '../domain/job-documents-api'
import type {
  JobDocType,
  JobDocumentHistoryEntry,
  JobDocumentInput,
  JobDocumentPreview,
  JobDocumentRecord,
  JobDocumentTask,
} from '../domain/job-documents-api'

const DOC_TYPE_OPTIONS: Array<{ value: JobDocType; label: string }> = [
  { value: 'cover_letter', label: '求职信' },
  { value: 'application_email', label: '投递邮件' },
  { value: 'hr_message', label: 'HR 沟通话术' },
  { value: 'self_intro', label: '自我介绍' },
]

const store = useResumeStore()
const versionsStore = useResumeVersionsStore()
const targetsStore = useJobTargetsStore()

const configs = ref<ModelConfig[]>([])
const identityFields = ref<IdentityField[]>([])
const verifiedEntries = ref<CareerEntry[]>([])
const records = ref<JobDocumentRecord[]>([])
const templates = ref<Template[]>([])
// 工单 11 AC2：一次任务最多一个模板（'' = 不使用模板）
const selectedTemplateId = ref<number | ''>('')

const docType = ref<JobDocType>('cover_letter')
const title = ref('')
const purpose = ref('')
const includeResume = ref(true)
const targetId = ref<number | ''>('')
const selectedEntryIds = ref<number[]>([])
const selectedIdentityIds = ref<number[]>([])
const allowedIdentityIds = ref<number[]>([])
const tone = ref('')
const salutation = ref('')
const emailSubject = ref('')
const channel = ref('')
const introDuration = ref<'1min' | '3min'>('1min')
const userContext = ref('')

const typeFilter = ref<JobDocType | ''>('')
const open = ref(false)
const previewLoading = ref(false)
const preview = ref<JobDocumentPreview | null>(null)
const task = ref<JobDocumentTask | null>(null)
const retryPreview = ref(false)
const status = ref('')
const error = ref('')

const detail = ref<JobDocumentRecord | null>(null)
const history = ref<JobDocumentHistoryEntry[]>([])
const editContent = ref('')
const editTitle = ref('')
const exportFormat = ref<'txt' | 'md' | 'pdf' | 'docx'>('txt')

const selectedConfig = computed(() => configs.value.find((config) => config.is_selected))
const selectedTarget = computed(() =>
  targetId.value === '' ? null : targetsStore.targets.find((target) => target.id === targetId.value) ?? null,
)

const canPreview = computed(() => {
  if (!selectedConfig.value || !title.value.trim()) return false
  if (includeResume.value && (!store.resume || store.isStale || store.saveStatus !== 'saved' || store.resume.parseStatus !== 'parsed'))
    return false
  if (docType.value === 'self_intro' && !introDuration.value) return false
  return true
})

const startHint = computed(() => {
  if (!selectedConfig.value) return '请先选择模型配置。'
  if (!title.value.trim()) return '请填写文档标题，用于区分同一类型的多份记录。'
  if (includeResume.value && (!store.resume || store.isStale || store.saveStatus !== 'saved' || store.resume.parseStatus !== 'parsed'))
    return '请先保存并解析当前结构化简历；或取消勾选「使用当前简历」生成通用文档。'
  if (docType.value === 'self_intro' && !introDuration.value) return '自我介绍需要选择 1 分钟或 3 分钟目标。'
  return ''
})

const filteredRecords = computed(() =>
  typeFilter.value === '' ? records.value : records.value.filter((record) => record.doc_type === typeFilter.value),
)

const pendingMarkers = computed(() => (detail.value ? detail.value.markers.filter((marker) => marker.state === 'pending') : []))

let source: EventSource | null = null

function buildInput(): JobDocumentInput | null {
  const config = selectedConfig.value
  const resume = store.resume
  if (!config || !title.value.trim()) return null
  if (includeResume.value && !resume) return null
  const input: JobDocumentInput = {
    doc_type: docType.value,
    title: title.value.trim(),
    purpose: purpose.value.trim() || null,
    raw_revision: resume?.rawRevision ?? 1,
    structure_revision: resume?.structureRevision ?? 1,
    config_id: config.id,
    include_resume: includeResume.value,
    resume_id: versionsStore.selectedId ?? null,
    job_target_id: selectedTarget.value?.id ?? null,
    career_entry_ids: [...selectedEntryIds.value],
    identity_field_ids: [...selectedIdentityIds.value],
    allow_identity_ids: [...allowedIdentityIds.value],
    user_context: userContext.value.trim() || null,
    template_id: selectedTemplateId.value === '' ? null : selectedTemplateId.value,
  }
  if (tone.value) input.tone = tone.value
  if (salutation.value) input.salutation = salutation.value
  if (emailSubject.value) input.email_subject = emailSubject.value
  if (channel.value) input.channel = channel.value
  if (docType.value === 'self_intro') input.intro_duration = introDuration.value
  return input
}

async function refreshPreview() {
  const request = buildInput()
  if (!request) return
  previewLoading.value = true
  try {
    preview.value = await previewJobDocument(request)
  } catch (cause) {
    preview.value = null
    error.value = cause instanceof Error ? cause.message : '无法读取最终发送预览。'
  } finally {
    previewLoading.value = false
  }
}

async function load() {
  error.value = ''
  await store.load()
  configs.value = await listModelConfigs().catch(() => [])
  identityFields.value = await listIdentityFields().catch(() => [])
  verifiedEntries.value = await listCareerEntries({ selectable_only: true }).catch(() => [])
  templates.value = await listTemplates().catch(() => [])
  if (versionsStore.selectedId !== null) {
    await targetsStore.load(versionsStore.selectedId).catch(() => undefined)
  }
  records.value = await listJobDocuments().catch(() => [])
}

onMounted(load)
onBeforeUnmount(() => source?.close())

watch(
  () => versionsStore.selectedId,
  async (versionId) => {
    if (versionId === null) return
    await targetsStore.load(versionId).catch(() => undefined)
    records.value = await listJobDocuments().catch(() => records.value)
  },
)

// 放行/选择变化 → 重新获取服务端最终外发预览
watch(
  [allowedIdentityIds, selectedIdentityIds, selectedEntryIds, docType, targetId, includeResume, selectedTemplateId],
  () => {
    if (open.value && !task.value && !retryPreview.value) void refreshPreview()
  },
)

async function begin() {
  if (!canPreview.value) {
    error.value = startHint.value || '无法发起求职文档生成。'
    return
  }
  task.value = null
  retryPreview.value = false
  error.value = ''
  status.value = ''
  preview.value = null
  open.value = true
  await refreshPreview()
}

function cancelDialog() {
  source?.close()
  open.value = false
  retryPreview.value = false
  if (!task.value?.record) task.value = null
}

function beginWatchJobDocTask(created: JobDocumentTask) {
  task.value = created
  source?.close()
  source = new EventSource(jobDocumentEventsUrl(created.task_id))
  source.addEventListener('status', (event) => {
    const update = JSON.parse((event as MessageEvent).data) as JobDocumentTask
    task.value = { ...task.value!, ...update }
    if (update.record) {
      status.value = '求职文档记录已保存'
      void refreshRecords()
      void openDetail(update.record.id)
    }
    if (update.error_category) error.value = update.error_category
    if (['succeeded', 'failed', 'cancelled', 'timeout'].includes(update.status)) source?.close()
  })
  source.onerror = () => {
    task.value = { ...task.value!, status: 'disconnected', error_category: '连接中断，可重新连接同一任务。' }
    error.value = '连接中断；任务已保留，可重新连接同一任务，不会自动重新提交请求。'
    source?.close()
  }
}

async function confirmSend() {
  const request = buildInput()
  const config = selectedConfig.value
  if (!request || !config) return
  status.value = '正在创建求职文档任务…'
  try {
    await refreshPreview()
    await confirmResumeOutbound(config.id)
    const created = await createJobDocumentTask(request)
    status.value = '正在生成求职文档…'
    retryPreview.value = false
    await startJobDocumentTask(created.task_id)
    beginWatchJobDocTask(created)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法创建求职文档任务。'
  }
}

async function confirmRetry() {
  const failedTask = task.value
  if (!failedTask) return
  status.value = '正在创建重试任务…'
  try {
    const retried = await retryJobDocumentTask(failedTask.task_id)
    retryPreview.value = false
    await startJobDocumentTask(retried.task_id)
    status.value = '正在生成求职文档…'
    beginWatchJobDocTask(retried)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法重试求职文档任务。'
    retryPreview.value = false
  }
}

async function cancelTask() {
  if (!task.value) return
  try {
    const cancelled = await cancelJobDocumentTask(task.value.task_id)
    task.value = { ...task.value, ...cancelled, error_category: cancelled.error_category ?? '用户已取消' }
    source?.close()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '取消任务失败。'
  }
}

async function refreshRecords() {
  records.value = await listJobDocuments(typeFilter.value ? { doc_type: typeFilter.value } : undefined).catch(
    () => records.value,
  )
}

watch(typeFilter, () => {
  void refreshRecords()
})

async function openDetail(documentId: string) {
  try {
    const value = await getJobDocument(documentId)
    detail.value = value.record
    history.value = value.history
    editContent.value = value.record.content
    editTitle.value = value.record.title
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法读取求职文档详情。'
  }
}

async function saveContent() {
  if (!detail.value) return
  try {
    const value = await updateJobDocument(detail.value.id, {
      content: editContent.value,
      title: editTitle.value.trim() || detail.value.title,
    })
    detail.value = value.record
    history.value = value.history
    status.value = '文档修改已保存（仅本记录，不回写简历或档案）'
    await refreshRecords()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '保存修改失败。'
  }
}

async function restoreVersion(historyId: number) {
  if (!detail.value) return
  try {
    const value = await restoreJobDocumentHistory(detail.value.id, historyId)
    detail.value = value.record
    history.value = value.history
    editContent.value = value.record.content
    editTitle.value = value.record.title
    status.value = '已恢复并选定该历史版本为当前版本'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '恢复历史版本失败。'
  }
}

async function handleMarker(markerId: string, state: 'pending' | 'confirmed') {
  if (!detail.value) return
  try {
    const value = await updateJobDocumentMarker(detail.value.id, markerId, state)
    detail.value = value.record
    await refreshRecords()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '处理需核实标记失败。'
  }
}

async function duplicateRecord() {
  if (!detail.value) return
  try {
    const value = await duplicateJobDocument(detail.value.id)
    status.value = '已复制为独立新记录'
    await refreshRecords()
    await openDetail(value.record.id)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '复制求职文档失败。'
  }
}

async function removeRecord() {
  if (!detail.value) return
  try {
    await deleteJobDocument(detail.value.id)
    status.value = '求职文档已删除（输入快照、原始生成结果与编辑历史一并删除）'
    detail.value = null
    history.value = []
    await refreshRecords()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '删除求职文档失败。'
  }
}

async function exportRecord() {
  if (!detail.value) return
  try {
    const blob = await fetchJobDocumentExport({ record_id: detail.value.id, format: exportFormat.value })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${detail.value.title || 'job-document'}.${exportFormat.value}`
    anchor.click()
    URL.revokeObjectURL(url)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '导出失败。'
  }
}

function staleLabel(record: JobDocumentRecord): string {
  const parts: string[] = []
  if (record.input_stale) parts.push('基于旧内容')
  if (record.target_stale) parts.push('基于旧目标')
  return parts.join(' · ')
}

const showScenarioSalutation = computed(() => ['cover_letter', 'application_email'].includes(docType.value))
</script>

<template>
  <main class="mx-auto min-h-screen max-w-6xl px-5 py-12 sm:px-8">
    <header class="mb-8 border-b border-slate-200 pb-6">
      <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
      <h1 class="text-3xl font-semibold tracking-tight text-slate-900">求职文档</h1>
      <p class="mt-2 max-w-3xl text-sm leading-6 text-slate-600">
        生成求职信、投递邮件、HR 沟通话术与自我介绍四类独立文档记录。可选当前有效简历、已核实档案条目、岗位目标（固定职位/公司/JD 快照）、身份字段与本次补充上下文；直接身份信息默认过滤并按次放行。沟通渠道仅作为生成上下文，本应用从不自动发送任何消息。
      </p>
      <p class="mt-2 max-w-3xl text-sm leading-6 text-slate-500">
        重生成创建新记录、不覆盖旧文档；编辑只作用于该文档。无法对应输入资料的事实表述标为需核实，由你自行处理，不会被自动删除或阻止导出。
      </p>
    </header>

    <p v-if="status" role="status" class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900" data-testid="job-doc-status">{{ status }}</p>
    <p v-if="error" role="alert" class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800" data-testid="job-doc-error">{{ error }}</p>

    <section class="mb-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 class="text-lg font-semibold text-slate-900">发起生成</h2>
      <p class="mt-1 text-sm text-slate-600">接收服务：{{ selectedConfig?.base_url || '尚未选择模型配置' }}</p>

      <div class="mt-4 grid gap-4 sm:grid-cols-2">
        <div>
          <span class="mb-1 block text-sm font-medium text-slate-700">文档类型</span>
          <div class="flex flex-wrap gap-3" role="radiogroup" aria-label="文档类型">
            <label v-for="option in DOC_TYPE_OPTIONS" :key="option.value" class="flex items-center gap-1.5 text-sm text-slate-700">
              <input
                v-model="docType"
                type="radio"
                name="job-doc-type"
                :value="option.value"
                class="accent-teal-600"
                :data-testid="`job-doc-type-${option.value}`"
              />
              {{ option.label }}
            </label>
          </div>
        </div>
        <div>
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-title">标题（区分同类型多份记录）</label>
          <input
            id="job-doc-title"
            v-model="title"
            class="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            placeholder="如：正式投递版 / 内推沟通版"
            data-testid="job-doc-title-input"
          />
        </div>
        <div>
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-purpose">用途（可选）</label>
          <input
            id="job-doc-purpose"
            v-model="purpose"
            class="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
            placeholder="如：秋招正式投递"
            data-testid="job-doc-purpose-input"
          />
        </div>
        <div>
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-target">岗位目标（可选，不选即通用文档）</label>
          <select id="job-doc-target" v-model="targetId" class="w-full rounded-lg border border-slate-300 px-2 py-1.5 text-sm" data-testid="job-doc-target-select">
            <option value="">无（通用文档）</option>
            <option v-for="target in targetsStore.targets" :key="target.id" :value="target.id">
              {{ target.position_name }}{{ target.company ? `（${target.company}）` : '' }}
            </option>
          </select>
        </div>
      </div>

      <label class="mt-4 flex items-center gap-2 text-sm text-slate-700">
        <input v-model="includeResume" type="checkbox" class="accent-teal-600" data-testid="job-doc-include-resume" />
        使用当前有效简历作为输入（{{ versionsStore.selected?.name || '未加载' }}）
      </label>

      <div class="mt-4">
        <span class="mb-1 block text-sm font-medium text-slate-700">已核实职业档案条目（可选，逐条选择）</span>
        <p v-if="!verifiedEntries.length" class="text-sm text-slate-500">暂无已核实条目；只有已核实条目可作为输入。</p>
        <ul class="max-h-40 space-y-1 overflow-auto rounded-lg border border-slate-200 p-2" aria-label="已核实档案条目">
          <li v-for="entry in verifiedEntries" :key="entry.id">
            <label class="flex items-center gap-2 text-sm text-slate-700">
              <input v-model="selectedEntryIds" type="checkbox" :value="entry.id" class="accent-teal-600" :data-testid="`job-doc-entry-${entry.id}`" />
              {{ entry.title || entry.org || `条目 ${entry.id}` }}
              <span class="text-xs text-slate-400">{{ entry.entry_type }}</span>
            </label>
          </li>
        </ul>
      </div>

      <div class="mt-4">
        <span class="mb-1 block text-sm font-medium text-slate-700">身份字段（纳入输入的字段默认过滤，可按字段逐次放行）</span>
        <p v-if="!identityFields.length" class="text-sm text-slate-500">暂无身份资料字段。</p>
        <ul class="space-y-1.5" aria-label="身份字段选择">
          <li v-for="field in identityFields" :key="field.id" class="flex flex-wrap items-center gap-4 rounded-lg border border-slate-100 px-3 py-1.5">
            <span class="text-sm text-slate-700">{{ field.label }}：{{ field.value }}</span>
            <label class="flex items-center gap-1 text-xs text-slate-600">
              <input v-model="selectedIdentityIds" type="checkbox" :value="field.id" class="accent-teal-600" :data-testid="`job-doc-identity-select-${field.id}`" />
              纳入输入
            </label>
            <label class="flex items-center gap-1 text-xs text-slate-600">
              <input v-model="allowedIdentityIds" type="checkbox" :value="field.id" class="accent-teal-600" :data-testid="`job-doc-identity-allow-${field.id}`" />
              本次放行外发
            </label>
          </li>
        </ul>
      </div>

      <div class="mt-4 grid gap-4 sm:grid-cols-2">
        <div>
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-tone">语气（可选）</label>
          <select id="job-doc-tone" v-model="tone" class="w-full rounded-lg border border-slate-300 px-2 py-1.5 text-sm" data-testid="job-doc-tone-select">
            <option value="">默认</option>
            <option value="正式">正式</option>
            <option value="简洁">简洁</option>
            <option value="亲切">亲切</option>
          </select>
        </div>
        <div v-if="showScenarioSalutation">
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-salutation">称呼（可选）</label>
          <input id="job-doc-salutation" v-model="salutation" class="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm" placeholder="如：尊敬的招聘经理" data-testid="job-doc-salutation-input" />
        </div>
        <div v-if="docType === 'application_email'">
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-subject">邮件主题（可选）</label>
          <input id="job-doc-subject" v-model="emailSubject" class="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm" placeholder="如：应聘高级前端工程师" data-testid="job-doc-subject-input" />
        </div>
        <div v-if="docType === 'hr_message'">
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-channel">沟通渠道（仅上下文，不自动发送）</label>
          <input id="job-doc-channel" v-model="channel" class="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm" placeholder="如：招聘平台私信" data-testid="job-doc-channel-input" />
        </div>
        <div v-if="docType === 'self_intro'">
          <span class="mb-1 block text-sm font-medium text-slate-700">时长目标</span>
          <div class="flex gap-4" role="radiogroup" aria-label="自我介绍时长目标">
            <label class="flex items-center gap-1.5 text-sm text-slate-700">
              <input v-model="introDuration" type="radio" name="job-doc-intro-duration" value="1min" class="accent-teal-600" data-testid="job-doc-duration-1min" />
              1 分钟
            </label>
            <label class="flex items-center gap-1.5 text-sm text-slate-700">
              <input v-model="introDuration" type="radio" name="job-doc-intro-duration" value="3min" class="accent-teal-600" data-testid="job-doc-duration-3min" />
              3 分钟
            </label>
          </div>
        </div>
      </div>

      <div class="mt-4">
        <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-context">本次补充上下文（只属于本次输入快照，不写入档案或身份资料）</label>
        <textarea
          id="job-doc-context"
          v-model="userContext"
          rows="3"
          class="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
          placeholder="如：重点突出某项目、投递渠道、期望薪资口径…"
          data-testid="job-doc-context-input"
        ></textarea>
      </div>

      <div class="mt-4">
        <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-template-select">自定义模板（可选，一次最多一个）</label>
        <select
          id="job-doc-template-select"
          v-model="selectedTemplateId"
          class="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
          data-testid="job-doc-template-select"
        >
          <option value="">不使用模板</option>
          <option v-for="template in templates.filter((item) => item.enabled)" :key="template.id" :value="template.id">
            {{ template.name }}
          </option>
        </select>
      </div>

      <div class="mt-4 flex items-center gap-3">
        <el-button type="primary" data-testid="job-doc-preview-button" :disabled="!canPreview" @click="begin">预览并发送</el-button>
        <p v-if="startHint" class="text-sm text-slate-500">{{ startHint }}</p>
      </div>
      <p v-if="records.length" class="mt-3 text-sm text-slate-500">已有 {{ records.length }} 份独立求职文档记录；重生成会创建新记录。</p>
    </section>

    <section v-if="detail" aria-label="求职文档详情" class="mb-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" data-testid="job-doc-detail">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 class="text-lg font-semibold text-slate-900">
            {{ detail.title }}
            <span class="ml-2 rounded-full bg-teal-50 px-2 py-0.5 text-xs font-medium text-teal-700">{{ detail.doc_type_label }}</span>
          </h2>
          <p class="mt-1 text-xs text-slate-500">
            生成于 {{ detail.created_at.slice(0, 19).replace('T', ' ') }}
            <span v-if="detail.resume_name"> · 简历：{{ detail.resume_name }}</span>
            <span v-if="detail.target_snapshot"> · 目标：{{ detail.target_snapshot.position_name }}</span>
          </p>
          <p v-if="staleLabel(detail)" class="mt-1 text-xs font-medium text-amber-700" data-testid="job-doc-detail-stale">{{ staleLabel(detail) }}</p>
        </div>
        <div class="flex flex-wrap gap-2">
          <el-button size="small" data-testid="job-doc-duplicate" @click="duplicateRecord">复制</el-button>
          <el-button size="small" data-testid="job-doc-delete" @click="removeRecord">删除</el-button>
        </div>
      </div>

      <div v-if="detail.markers.length" class="mt-4" data-testid="job-doc-markers">
        <h3 class="text-sm font-semibold text-slate-700">需核实内容（{{ pendingMarkers.length }} 待处理）</h3>
        <p class="mt-1 text-xs text-slate-500">这些表述无法在当次输入资料中找到对应依据；标记不会被自动删除或判假，也不阻止保存与导出。</p>
        <ul class="mt-2 space-y-2">
          <li
            v-for="marker in detail.markers"
            :key="marker.id"
            class="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm"
            data-testid="job-doc-marker-item"
          >
            <p class="text-amber-900">「{{ marker.quote }}」</p>
            <p v-if="marker.reason" class="mt-0.5 text-xs text-amber-700">{{ marker.reason }}</p>
            <div class="mt-1 flex items-center gap-3">
              <span class="text-xs font-medium" :class="marker.state === 'confirmed' ? 'text-emerald-700' : 'text-amber-700'">
                {{ marker.state === 'confirmed' ? `已核实（用户确认 ${marker.decided_at?.slice(0, 19).replace('T', ' ') ?? ''}）` : '待处理' }}
              </span>
              <button
                v-if="marker.state === 'pending'"
                type="button"
                class="text-xs font-medium text-teal-700 underline"
                :data-testid="`job-doc-marker-confirm-${marker.id}`"
                @click="handleMarker(marker.id, 'confirmed')"
              >
                标记为已核实
              </button>
              <button
                v-else
                type="button"
                class="text-xs font-medium text-slate-500 underline"
                :data-testid="`job-doc-marker-reset-${marker.id}`"
                @click="handleMarker(marker.id, 'pending')"
              >
                恢复待处理
              </button>
            </div>
          </li>
        </ul>
      </div>

      <div class="mt-4 grid gap-4 sm:grid-cols-2">
        <div>
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-edit-title">标题</label>
          <input id="job-doc-edit-title" v-model="editTitle" class="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm" data-testid="job-doc-edit-title" />
        </div>
        <div class="flex items-end">
          <el-button type="primary" size="small" data-testid="job-doc-save" @click="saveContent">保存修改</el-button>
        </div>
      </div>
      <label class="mt-3 block text-sm font-medium text-slate-700" for="job-doc-edit-content">当前内容（编辑只作用于本记录）</label>
      <textarea
        id="job-doc-edit-content"
        v-model="editContent"
        rows="8"
        class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
        data-testid="job-doc-content-editor"
      ></textarea>

      <details class="mt-4">
        <summary class="cursor-pointer text-sm font-medium text-slate-600">原始生成结果（不可变）</summary>
        <pre class="mt-2 max-h-48 overflow-auto rounded-xl bg-slate-100 p-3 text-xs whitespace-pre-wrap" data-testid="job-doc-raw-output">{{ detail.raw_output }}</pre>
      </details>

      <div class="mt-4">
        <h3 class="text-sm font-semibold text-slate-700">编辑历史 / 版本（{{ history.length }}）</h3>
        <ul class="mt-2 space-y-1.5" aria-label="编辑历史">
          <li
            v-for="entry in history"
            :key="entry.id"
            class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm"
            data-testid="job-doc-history-item"
          >
            <span class="text-slate-700">
              {{ entry.summary }}
              <span class="text-xs text-slate-400">{{ entry.created_at.slice(0, 19).replace('T', ' ') }}</span>
              <span v-if="entry.is_current" class="ml-1 rounded-full bg-teal-50 px-2 py-0.5 text-xs text-teal-700" data-testid="job-doc-history-current">当前版本</span>
            </span>
            <button
              v-if="!entry.is_current"
              type="button"
              class="text-xs font-medium text-teal-700 underline"
              :data-testid="`job-doc-history-restore-${entry.id}`"
              @click="restoreVersion(entry.id)"
            >
              恢复并选定
            </button>
          </li>
        </ul>
      </div>

      <div class="mt-4 flex flex-wrap items-end gap-3">
        <div>
          <label class="mb-1 block text-sm font-medium text-slate-700" for="job-doc-export-format">导出格式</label>
          <select id="job-doc-export-format" v-model="exportFormat" class="rounded-lg border border-slate-300 px-2 py-1.5 text-sm" data-testid="job-doc-export-format">
            <option value="txt">纯文本</option>
            <option value="md">Markdown</option>
            <option value="pdf">PDF</option>
            <option value="docx">Word</option>
          </select>
        </div>
        <el-button size="small" data-testid="job-doc-export" @click="exportRecord">导出</el-button>
        <p class="text-xs text-slate-500">导出只含本文档内容与必要标识，不含完整简历、档案或输入快照。</p>
      </div>
    </section>

    <section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="text-lg font-semibold text-slate-900">求职文档记录</h2>
        <div class="flex items-center gap-2">
          <label class="text-sm text-slate-600" for="job-doc-type-filter">按类型筛选</label>
          <select id="job-doc-type-filter" v-model="typeFilter" class="rounded-lg border border-slate-300 px-2 py-1 text-sm" data-testid="job-doc-type-filter">
            <option value="">全部类型</option>
            <option v-for="option in DOC_TYPE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
        </div>
      </div>
      <p v-if="!filteredRecords.length" class="mt-4 text-sm text-slate-500">尚无求职文档记录。</p>
      <ul v-else class="mt-4 space-y-3" aria-label="求职文档列表">
        <li
          v-for="record in filteredRecords"
          :key="record.id"
          class="rounded-xl border border-slate-200 p-4"
          data-testid="job-doc-record-item"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p class="text-xs font-medium text-slate-500">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span class="ml-1 rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">{{ record.doc_type_label }}</span>
                <span v-if="record.resume_name" class="ml-1">· {{ record.resume_name }}</span>
              </p>
              <h3 class="mt-1 font-semibold text-slate-900">{{ record.title }}</h3>
              <p class="mt-1 line-clamp-2 text-sm text-slate-600">{{ record.content }}</p>
              <p v-if="record.markers.length" class="mt-1 text-xs text-amber-700">
                需核实 {{ record.markers.filter((marker) => marker.state === 'pending').length }} / {{ record.markers.length }}
              </p>
            </div>
            <div class="flex items-center gap-2">
              <span
                v-if="staleLabel(record)"
                class="rounded-full bg-amber-100 px-2 py-1 text-xs font-medium text-amber-800"
                data-testid="job-doc-record-stale"
              >{{ staleLabel(record) }}</span>
              <el-button size="small" :data-testid="`job-doc-open-${record.id}`" @click="openDetail(record.id)">打开</el-button>
            </div>
          </div>
        </li>
      </ul>
    </section>

    <el-dialog v-model="open" title="发送预览" width="min(760px, 92vw)" :close-on-click-modal="false" data-testid="job-doc-preview-dialog">
      <template v-if="!task?.record && retryPreview">
        <p class="text-sm font-medium text-slate-700">重试将创建新的求职文档任务，原任务状态保留不变。</p>
        <p class="mt-3 text-sm text-slate-600">重试使用的输入（来自原任务快照）：</p>
        <pre class="mt-2 max-h-64 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap" data-testid="job-doc-retry-snapshot">{{ task?.input_snapshot?.outbound_text }}</pre>
        <p v-if="task?.params?.template_snapshot" class="mt-2 text-sm text-slate-700" data-testid="job-doc-retry-template">
          模板快照：{{ (task.params.template_snapshot as { template_name?: string }).template_name ?? '（无名称）' }}
        </p>
        <p class="mt-3 text-sm text-slate-600">重试沿用固定快照与参数，不会按当前简历重新生成。</p>
      </template>
      <template v-else-if="!task?.record">
        <p class="text-sm leading-6 text-slate-700" data-testid="job-doc-preview-service">
          接收服务：{{ preview?.service.name || selectedConfig?.name || '未选择' }}
          （Base URL：{{ preview?.service.base_url || selectedConfig?.base_url || '未选择' }}，
          模型：{{ preview?.service.model_name || selectedConfig?.model_name || '未知' }}）
        </p>
        <div class="mt-3 rounded-xl border border-slate-200 p-3 text-sm text-slate-700" data-testid="job-doc-fact-constraints">
          <p class="font-medium">事实与隐私约束（优先于模板规则）</p>
          <ul class="mt-1 list-inside list-disc space-y-0.5 text-xs text-slate-600">
            <li v-for="line in preview?.fact_constraints ?? []" :key="line">{{ line }}</li>
          </ul>
        </div>
        <p v-if="preview?.template" class="mt-2 text-sm text-slate-700" data-testid="job-doc-preview-template">
          模板：{{ preview.template.template_name }}（快照于 {{ preview.template.snapshot_at }} 钉入任务）
        </p>
        <p class="mt-1 text-xs text-slate-500">沟通渠道仅作为上下文包含在输入中；本应用不会代为发送邮件或消息。</p>
        <p class="mt-3 text-sm font-medium text-slate-700">实际发送文本预览：</p>
        <p v-if="previewLoading" class="mt-2 text-sm text-slate-500">正在读取最终发送预览…</p>
        <pre v-else class="mt-2 max-h-64 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap" data-testid="job-doc-outbound-text">{{ preview?.input_snapshot.outbound_text }}</pre>
        <div class="mt-3 rounded-xl border border-slate-200 p-3" data-testid="job-doc-identity-filter">
          <p class="text-sm font-medium text-slate-700">身份信息过滤结果（默认过滤，按次放行）</p>
          <ul class="mt-1 space-y-0.5 text-xs text-slate-600">
            <li v-for="field in identityFields" :key="field.id">
              {{ field.label }}：
              <span v-if="preview?.identity_filter.released.includes(field.id)" class="font-medium text-emerald-700">本次放行</span>
              <span v-else-if="preview?.identity_filter.filtered.includes(field.id)" class="font-medium text-amber-700">已过滤</span>
              <span v-else class="text-slate-400">未出现</span>
            </li>
            <li v-if="!identityFields.length" class="text-slate-400">无身份资料字段</li>
          </ul>
        </div>
        <p v-if="task?.status" class="mt-3 text-sm text-slate-600" data-testid="job-doc-task-status">任务状态：{{ task.status }}</p>
        <p v-if="task?.error_category" role="alert" class="mt-3 text-sm text-rose-700" data-testid="job-doc-task-error">{{ task.error_category }}</p>
      </template>
      <template v-else>
        <p class="text-sm text-slate-600" data-testid="job-doc-task-success">求职文档记录已保存，独立于简历与职业档案；当前简历不会被自动覆盖。</p>
      </template>
      <template #footer>
        <template v-if="retryPreview && !task?.record">
          <el-button data-testid="job-doc-retry-back" @click="retryPreview = false">返回</el-button>
          <el-button type="primary" data-testid="job-doc-retry-confirm" @click="confirmRetry">确认重试</el-button>
        </template>
        <template v-else-if="!task?.record && task">
          <el-button v-if="task.status === 'failed'" data-testid="job-doc-retry" @click="retryPreview = true">重试</el-button>
          <el-button data-testid="job-doc-cancel" @click="cancelTask">取消任务</el-button>
        </template>
        <template v-else>
          <el-button data-testid="job-doc-close" @click="cancelDialog">关闭</el-button>
        </template>
        <el-button
          v-if="!task?.record && !task && !retryPreview"
          type="primary"
          data-testid="confirm-job-doc-send"
          :disabled="previewLoading"
          @click="confirmSend"
        >
          确认并发送
        </el-button>
      </template>
    </el-dialog>
  </main>
</template>
