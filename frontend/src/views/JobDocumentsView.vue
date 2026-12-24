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
  <div class="stack" data-od-id="page-job-documents">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / JOB DOCUMENTS</div>
      <h1>求职文档</h1>
      <p class="page-lead">
        生成求职信、投递邮件、HR 沟通话术与自我介绍四类独立文档记录。可选当前有效简历、已核实档案条目、岗位目标（固定职位/公司/JD 快照）、身份字段与本次补充上下文；直接身份信息默认过滤并按次放行。沟通渠道仅作为生成上下文，本应用从不自动发送任何消息。
      </p>
      <p class="page-note">
        重生成创建新记录、不覆盖旧文档；编辑只作用于该文档。无法对应输入资料的事实表述标为需核实，由你自行处理，不会被自动删除或阻止导出。
      </p>
    </header>

    <p v-if="status" role="status" class="status-bar status-ok" data-testid="job-doc-status">{{ status }}</p>
    <p v-if="error" role="alert" class="status-bar status-err" data-testid="job-doc-error">{{ error }}</p>

    <section class="panel" data-od-id="panel-jobdoc-start">
      <div class="panel-head">
        <h2>发起生成</h2>
        <span class="xs muted">接收服务：{{ selectedConfig?.base_url || '尚未选择模型配置' }}</span>
      </div>
      <div class="panel-body stack-sm">
        <div class="field">
          <label>文档类型</label>
          <div class="radio-seg" role="radiogroup" aria-label="文档类型">
            <label
              v-for="option in DOC_TYPE_OPTIONS"
              :key="option.value"
              class="seg"
              :class="{ on: docType === option.value }"
              style="display: inline-flex; align-items: center; gap: 6px"
            >
              <input
                v-model="docType"
                type="radio"
                name="job-doc-type"
                :value="option.value"
                style="accent-color: var(--accent)"
                :data-testid="`job-doc-type-${option.value}`"
              />
              {{ option.label }}
            </label>
          </div>
        </div>

        <div class="grid-2">
          <div class="field">
            <label for="job-doc-title">标题（区分同类型多份记录）</label>
            <input
              id="job-doc-title"
              v-model="title"
              class="input"
              placeholder="如：正式投递版 / 内推沟通版"
              data-testid="job-doc-title-input"
            />
          </div>
          <div class="field">
            <label for="job-doc-purpose">用途（可选）</label>
            <input
              id="job-doc-purpose"
              v-model="purpose"
              class="input"
              placeholder="如：秋招正式投递"
              data-testid="job-doc-purpose-input"
            />
          </div>
          <div class="field">
            <label for="job-doc-target">岗位目标（可选，不选即通用文档）</label>
            <select id="job-doc-target" v-model="targetId" class="select" data-testid="job-doc-target-select">
              <option value="">无（通用文档）</option>
              <option v-for="target in targetsStore.targets" :key="target.id" :value="target.id">
                {{ target.position_name }}{{ target.company ? `（${target.company}）` : '' }}
              </option>
            </select>
          </div>
          <div class="field">
            <label for="job-doc-tone">语气（可选）</label>
            <select id="job-doc-tone" v-model="tone" class="select" data-testid="job-doc-tone-select">
              <option value="">默认</option>
              <option value="正式">正式</option>
              <option value="简洁">简洁</option>
              <option value="亲切">亲切</option>
            </select>
          </div>
        </div>

        <label class="check">
          <input v-model="includeResume" type="checkbox" data-testid="job-doc-include-resume" />
          <span>使用当前有效简历作为输入（{{ versionsStore.selected?.name || '未加载' }}）</span>
        </label>

        <div class="grid-2">
          <div class="field">
            <label>已核实职业档案条目（可选，逐条选择）</label>
            <p v-if="!verifiedEntries.length" class="xs muted">暂无已核实条目；只有已核实条目可作为输入。</p>
            <ul
              class="panel-inner"
              style="max-height: 148px; overflow: auto; display: grid; gap: 4px"
              aria-label="已核实档案条目"
            >
              <li v-for="entry in verifiedEntries" :key="entry.id">
                <label class="check">
                  <input
                    v-model="selectedEntryIds"
                    type="checkbox"
                    :value="entry.id"
                    :data-testid="`job-doc-entry-${entry.id}`"
                  />
                  <span>{{ entry.title || entry.org || `条目 ${entry.id}` }}</span>
                  <span class="xs muted">{{ entry.entry_type }}</span>
                </label>
              </li>
            </ul>
          </div>
          <div class="field">
            <label>身份字段（纳入输入的字段默认过滤，可按字段逐次放行）</label>
            <p v-if="!identityFields.length" class="xs muted">暂无身份资料字段。</p>
            <ul
              class="panel-inner"
              style="max-height: 148px; overflow: auto; display: grid; gap: 4px"
              aria-label="身份字段选择"
            >
              <li v-for="field in identityFields" :key="field.id" class="row" style="gap: 8px">
                <span class="xs grow">{{ field.label }}：{{ field.value }}</span>
                <label class="check">
                  <input
                    v-model="selectedIdentityIds"
                    type="checkbox"
                    :value="field.id"
                    :data-testid="`job-doc-identity-select-${field.id}`"
                  />
                  <span class="xs">纳入输入</span>
                </label>
                <label class="check">
                  <input
                    v-model="allowedIdentityIds"
                    type="checkbox"
                    :value="field.id"
                    :data-testid="`job-doc-identity-allow-${field.id}`"
                  />
                  <span class="xs">本次放行外发</span>
                </label>
              </li>
            </ul>
          </div>
        </div>

        <div
          v-if="showScenarioSalutation || docType === 'application_email' || docType === 'hr_message' || docType === 'self_intro'"
          class="grid-2"
        >
          <div v-if="showScenarioSalutation" class="field">
            <label for="job-doc-salutation">称呼（可选）</label>
            <input
              id="job-doc-salutation"
              v-model="salutation"
              class="input"
              placeholder="如：尊敬的招聘经理"
              data-testid="job-doc-salutation-input"
            />
          </div>
          <div v-if="docType === 'application_email'" class="field">
            <label for="job-doc-subject">邮件主题（可选）</label>
            <input
              id="job-doc-subject"
              v-model="emailSubject"
              class="input"
              placeholder="如：应聘高级前端工程师"
              data-testid="job-doc-subject-input"
            />
          </div>
          <div v-if="docType === 'hr_message'" class="field">
            <label for="job-doc-channel">沟通渠道（仅上下文，不自动发送）</label>
            <input
              id="job-doc-channel"
              v-model="channel"
              class="input"
              placeholder="如：招聘平台私信"
              data-testid="job-doc-channel-input"
            />
          </div>
          <div v-if="docType === 'self_intro'" class="field">
            <label>时长目标</label>
            <div class="row" role="radiogroup" aria-label="自我介绍时长目标">
              <label class="small" style="display: inline-flex; align-items: center; gap: 6px">
                <input
                  v-model="introDuration"
                  type="radio"
                  name="job-doc-intro-duration"
                  value="1min"
                  style="accent-color: var(--accent)"
                  data-testid="job-doc-duration-1min"
                />
                1 分钟
              </label>
              <label class="small" style="display: inline-flex; align-items: center; gap: 6px">
                <input
                  v-model="introDuration"
                  type="radio"
                  name="job-doc-intro-duration"
                  value="3min"
                  style="accent-color: var(--accent)"
                  data-testid="job-doc-duration-3min"
                />
                3 分钟
              </label>
            </div>
          </div>
        </div>

        <div class="field">
          <label for="job-doc-context">本次补充上下文（只属于本次输入快照，不写入档案或身份资料）</label>
          <textarea
            id="job-doc-context"
            v-model="userContext"
            rows="3"
            class="textarea"
            placeholder="如：重点突出某项目、投递渠道、期望薪资口径…"
            data-testid="job-doc-context-input"
          ></textarea>
        </div>

        <div class="field">
          <label for="job-doc-template-select">自定义模板（可选，一次最多一个）</label>
          <select
            id="job-doc-template-select"
            v-model="selectedTemplateId"
            class="select"
            data-testid="job-doc-template-select"
          >
            <option value="">不使用模板</option>
            <option v-for="template in templates.filter((item) => item.enabled)" :key="template.id" :value="template.id">
              {{ template.name }}
            </option>
          </select>
        </div>

        <div class="row-between">
          <span v-if="records.length" class="xs muted">已有 {{ records.length }} 份独立求职文档记录；重生成会创建新记录。</span>
          <div class="row">
            <el-button type="primary" data-testid="job-doc-preview-button" :disabled="!canPreview" @click="begin">预览并发送</el-button>
            <p v-if="startHint" class="xs muted">{{ startHint }}</p>
          </div>
        </div>
      </div>
    </section>

    <section
      v-if="detail"
      aria-label="求职文档详情"
      class="panel"
      data-testid="job-doc-detail"
      data-od-id="panel-jobdoc-detail"
    >
      <div class="panel-head">
        <div class="grow">
          <div class="list-title">
            <h2>{{ detail.title }}</h2>
            <span class="tag tag-accent">{{ detail.doc_type_label }}</span>
          </div>
          <p class="xs muted mt-2">
            生成于 {{ detail.created_at.slice(0, 19).replace('T', ' ') }}
            <span v-if="detail.resume_name"> · 简历：{{ detail.resume_name }}</span>
            <span v-if="detail.target_snapshot"> · 目标：{{ detail.target_snapshot.position_name }}</span>
          </p>
          <p v-if="staleLabel(detail)" class="tag tag-warn mt-2" data-testid="job-doc-detail-stale">
            {{ staleLabel(detail) }}
          </p>
        </div>
        <div class="row">
          <el-button size="small" data-testid="job-doc-duplicate" @click="duplicateRecord">复制</el-button>
          <el-button size="small" data-testid="job-doc-delete" @click="removeRecord">删除</el-button>
        </div>
      </div>

      <div class="panel-body stack-sm">
        <div v-if="detail.markers.length" class="stack-sm" data-testid="job-doc-markers" data-od-id="panel-jobdoc-markers">
          <h3 class="small">需核实内容（{{ pendingMarkers.length }} 待处理）</h3>
          <p class="xs muted">
            这些表述无法在当次输入资料中找到对应依据；标记不会被自动删除或判假，也不阻止保存与导出。
          </p>
          <ul class="stack-sm">
            <li
              v-for="marker in detail.markers"
              :key="marker.id"
              class="panel-inner"
              data-testid="job-doc-marker-item"
            >
              <p class="small" style="color: var(--fg-2)">「{{ marker.quote }}」</p>
              <p v-if="marker.reason" class="xs muted mt-2">{{ marker.reason }}</p>
              <div class="row-between mt-2">
                <span class="tag" :class="marker.state === 'confirmed' ? 'tag-ok' : 'tag-warn'">
                  {{
                    marker.state === 'confirmed'
                      ? `已核实（用户确认 ${marker.decided_at?.slice(0, 19).replace('T', ' ') ?? ''}）`
                      : '待处理'
                  }}
                </span>
                <button
                  v-if="marker.state === 'pending'"
                  type="button"
                  class="btn btn-sm btn-ghost"
                  :data-testid="`job-doc-marker-confirm-${marker.id}`"
                  @click="handleMarker(marker.id, 'confirmed')"
                >
                  标记为已核实
                </button>
                <button
                  v-else
                  type="button"
                  class="btn btn-sm btn-ghost"
                  :data-testid="`job-doc-marker-reset-${marker.id}`"
                  @click="handleMarker(marker.id, 'pending')"
                >
                  恢复待处理
                </button>
              </div>
            </li>
          </ul>
        </div>

        <div class="row-between" data-od-id="panel-jobdoc-edit">
          <div class="field grow" style="max-width: 480px">
            <label for="job-doc-edit-title">标题</label>
            <input id="job-doc-edit-title" v-model="editTitle" class="input" data-testid="job-doc-edit-title" />
          </div>
          <el-button type="primary" size="small" data-testid="job-doc-save" @click="saveContent">保存修改</el-button>
        </div>
        <div class="field">
          <label for="job-doc-edit-content">当前内容（编辑只作用于本记录）</label>
          <textarea
            id="job-doc-edit-content"
            v-model="editContent"
            rows="8"
            class="textarea"
            data-testid="job-doc-content-editor"
          ></textarea>
        </div>

        <details class="fold">
          <summary>原始生成结果（不可变）</summary>
          <div class="fold-body">
            <pre class="pre cn" data-testid="job-doc-raw-output">{{ detail.raw_output }}</pre>
          </div>
        </details>

        <div class="stack-sm">
          <h3 class="small">编辑历史 / 版本（{{ history.length }}）</h3>
          <ul class="stack-sm" aria-label="编辑历史">
            <li
              v-for="entry in history"
              :key="entry.id"
              class="list-row"
              data-testid="job-doc-history-item"
            >
              <div class="grow">
                <span class="small">{{ entry.summary }}</span>
                <span class="xs muted"> {{ entry.created_at.slice(0, 19).replace('T', ' ') }}</span>
                <span v-if="entry.is_current" class="tag tag-accent" data-testid="job-doc-history-current">当前版本</span>
              </div>
              <div class="list-actions">
                <button
                  v-if="!entry.is_current"
                  type="button"
                  class="btn btn-sm btn-ghost"
                  :data-testid="`job-doc-history-restore-${entry.id}`"
                  @click="restoreVersion(entry.id)"
                >
                  恢复并选定
                </button>
              </div>
            </li>
          </ul>
        </div>

        <div class="row">
          <div class="field">
            <label for="job-doc-export-format">导出格式</label>
            <select
              id="job-doc-export-format"
              v-model="exportFormat"
              class="select"
              style="width: auto"
              data-testid="job-doc-export-format"
            >
              <option value="txt">纯文本</option>
              <option value="md">Markdown</option>
              <option value="pdf">PDF</option>
              <option value="docx">Word</option>
            </select>
          </div>
          <el-button size="small" data-testid="job-doc-export" @click="exportRecord">导出</el-button>
          <span class="xs muted">导出只含本文档内容与必要标识，不含完整简历、档案或输入快照。</span>
        </div>
      </div>
    </section>

    <section class="panel" aria-label="求职文档列表" data-od-id="list-jobdoc-records">
      <div class="panel-head">
        <h2>求职文档记录</h2>
        <div class="row">
          <label class="xs muted" for="job-doc-type-filter">按类型筛选</label>
          <select
            id="job-doc-type-filter"
            v-model="typeFilter"
            class="select"
            style="width: auto; min-height: 36px"
            data-testid="job-doc-type-filter"
          >
            <option value="">全部类型</option>
            <option v-for="option in DOC_TYPE_OPTIONS" :key="option.value" :value="option.value">
              {{ option.label }}
            </option>
          </select>
        </div>
      </div>
      <div class="panel-body">
        <div v-if="!filteredRecords.length" class="empty">尚无求职文档记录。</div>
        <template v-else>
          <article
            v-for="record in filteredRecords"
            :key="record.id"
            class="list-row"
            data-testid="job-doc-record-item"
            data-od-id="jobdoc-record"
          >
            <div class="grow">
              <div class="list-meta">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span class="tag tag-noicon">{{ record.doc_type_label }}</span>
                <span v-if="record.resume_name"> · {{ record.resume_name }}</span>
              </div>
              <div class="list-title">
                <span>{{ record.title }}</span>
                <span v-if="record.markers.length" class="tag tag-warn">
                  需核实 {{ record.markers.filter((marker) => marker.state === 'pending').length }} / {{ record.markers.length }}
                </span>
                <span v-if="staleLabel(record)" class="tag tag-warn" data-testid="job-doc-record-stale">
                  {{ staleLabel(record) }}
                </span>
              </div>
              <p
                class="small dim"
                style="display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden"
              >
                {{ record.content }}
              </p>
            </div>
            <div class="list-actions">
              <el-button size="small" :data-testid="`job-doc-open-${record.id}`" @click="openDetail(record.id)">打开</el-button>
            </div>
          </article>
        </template>
      </div>
    </section>

    <el-dialog
      v-model="open"
      title="发送预览"
      width="min(760px, 92vw)"
      :close-on-click-modal="false"
      data-testid="job-doc-preview-dialog"
    >
      <template v-if="!task?.record && retryPreview">
        <p class="small" style="font-weight: 600">重试将创建新的求职文档任务，原任务状态保留不变。</p>
        <p class="small mt-3">重试使用的输入（来自原任务快照）：</p>
        <pre class="pre mt-2" data-testid="job-doc-retry-snapshot">{{ task?.input_snapshot?.outbound_text }}</pre>
        <p v-if="task?.params?.template_snapshot" class="small mt-2" data-testid="job-doc-retry-template">
          模板快照：{{ (task.params.template_snapshot as { template_name?: string }).template_name ?? '（无名称）' }}
        </p>
        <p class="small mt-3">重试沿用固定快照与参数，不会按当前简历重新生成。</p>
      </template>
      <template v-else-if="!task?.record">
        <p class="small" data-testid="job-doc-preview-service">
          接收服务：{{ preview?.service.name || selectedConfig?.name || '未选择' }}
          （Base URL：{{ preview?.service.base_url || selectedConfig?.base_url || '未选择' }}，
          模型：{{ preview?.service.model_name || selectedConfig?.model_name || '未知' }}）
        </p>
        <div class="panel-inner mt-3" data-testid="job-doc-fact-constraints">
          <p class="small" style="font-weight: 600">事实与隐私约束（优先于模板规则）</p>
          <ul class="bullets mt-2">
            <li v-for="line in preview?.fact_constraints ?? []" :key="line">{{ line }}</li>
          </ul>
        </div>
        <p v-if="preview?.template" class="small mt-2" data-testid="job-doc-preview-template">
          模板：{{ preview.template.template_name }}（快照于 {{ preview.template.snapshot_at }} 钉入任务）
        </p>
        <p class="xs muted mt-2">沟通渠道仅作为上下文包含在输入中；本应用不会代为发送邮件或消息。</p>
        <p class="small mt-3" style="font-weight: 600">实际发送文本预览：</p>
        <p v-if="previewLoading" class="small mt-2">正在读取最终发送预览…</p>
        <pre v-else class="pre mt-2" data-testid="job-doc-outbound-text">{{ preview?.input_snapshot.outbound_text }}</pre>
        <div class="panel-inner mt-3" data-testid="job-doc-identity-filter">
          <p class="small" style="font-weight: 600">身份信息过滤结果（默认过滤，按次放行）</p>
          <ul class="stack-sm mt-2">
            <li v-for="field in identityFields" :key="field.id" class="xs">
              {{ field.label }}：
              <span v-if="preview?.identity_filter.released.includes(field.id)" class="tag tag-ok">本次放行</span>
              <span v-else-if="preview?.identity_filter.filtered.includes(field.id)" class="tag tag-warn">已过滤</span>
              <span v-else class="muted">未出现</span>
            </li>
            <li v-if="!identityFields.length" class="xs muted">无身份资料字段</li>
          </ul>
        </div>
        <p v-if="task?.status" class="small dim mt-3" data-testid="job-doc-task-status">任务状态：{{ task.status }}</p>
        <p
          v-if="task?.error_category"
          role="alert"
          class="small mt-3"
          style="color: var(--danger)"
          data-testid="job-doc-task-error"
        >
          {{ task.error_category }}
        </p>
      </template>
      <template v-else>
        <p class="small" data-testid="job-doc-task-success">
          求职文档记录已保存，独立于简历与职业档案；当前简历不会被自动覆盖。
        </p>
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
  </div>
</template>
