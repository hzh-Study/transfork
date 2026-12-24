<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useResumeStore } from '../stores/resume'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { useJobTargetsStore } from '../stores/jobTargets'
import {
  INTERVIEW_CATEGORIES,
  INTERVIEW_STATUS_OPTIONS,
  cancelInterviewTask,
  createInterviewTask,
  deleteInterviewQuestion,
  deleteInterviewRecord,
  editInterviewAdvice,
  editInterviewQuestion,
  fetchInterviewHandbookExport,
  getInterviewRecord,
  interviewEventsUrl,
  listInterviewRecordHistory,
  listInterviewRecords,
  previewInterview,
  regenerateInterviewQuestion,
  restoreInterviewRecordHistory,
  retryInterviewTask,
  selectInterviewQuestionVersion,
  startInterviewTask,
  updateInterviewRecordStatus,
} from '../domain/interview-api'
import type {
  InterviewHistoryEntry,
  InterviewInput,
  InterviewPreview,
  InterviewQuestion,
  InterviewRecord,
  InterviewTask,
} from '../domain/interview-api'
import { confirmResumeOutbound, listModelConfigs } from '../domain/model-config-api'
import type { ModelConfig } from '../domain/model-config-api'
import { listCareerEntries } from '../domain/career-profile-api'
import type { CareerEntry } from '../domain/career-profile-api'
import { listIdentityFields } from '../domain/identity-api'
import type { IdentityField } from '../domain/identity-api'
import { listTemplates } from '../domain/templates-api'
import type { Template } from '../domain/templates-api'

const store = useResumeStore()
const versionsStore = useResumeVersionsStore()
const targetsStore = useJobTargetsStore()

const configs = ref<ModelConfig[]>([])
const records = ref<InterviewRecord[]>([])
const careerEntries = ref<CareerEntry[]>([])
const identityFields = ref<IdentityField[]>([])
const templates = ref<Template[]>([])
const activeRecord = ref<InterviewRecord | null>(null)

// 预览对话框输入
const previewOpen = ref(false)
const previewLoading = ref(false)
const preview = ref<InterviewPreview | null>(null)
const selectedCategories = ref<string[]>(INTERVIEW_CATEGORIES.map((item) => item.value))
const questionCount = ref(6)
const previewTargetId = ref<number | ''>('')
const selectedEntryIds = ref<number[]>([])
const includeUnrecognized = ref(false)
const allowedIdentityIds = ref<number[]>([])
const supplementaryContext = ref('')
// 工单 11 AC2：一次任务最多一个模板（'' = 不使用模板）
const selectedTemplateId = ref<number | ''>('')

// 任务与重试
const task = ref<InterviewTask | null>(null)
const retryPreview = ref(false)
const status = ref('')
const error = ref('')

// 记录编辑子对话框
const editQuestionOpen = ref(false)
const editQuestionId = ref<number | null>(null)
const editForm = ref({ question: '', star_points: '', reference_answer: '' })
const pendingDeleteQuestionId = ref<number | null>(null)
const adviceDraft = ref('')
const historyOpen = ref(false)
const historyEntries = ref<InterviewHistoryEntry[]>([])
const exportOpen = ref(false)
const exportFormat = ref<'txt' | 'md' | 'pdf' | 'docx'>('md')
const exportSelectedIds = ref<number[]>([])
const exportIncludeMeta = ref(true)
const deleteRecordOpen = ref(false)

const selectedConfig = computed(() => configs.value.find((config) => config.is_selected))
const canStart = computed(
  () =>
    Boolean(
    store.resume &&
      !store.isStale &&
      store.saveStatus === 'saved' &&
      store.resume.parseStatus === 'parsed' &&
      selectedConfig.value,
    ),
)
const startHint = computed(() => {
  if (!store.resume || store.isStale || store.saveStatus !== 'saved' || store.resume.parseStatus !== 'parsed')
    return '请先保存并解析当前结构化简历；过期、未保存或解析失败内容不能发起面试准备。'
  if (!selectedConfig.value) return '请先选择模型配置。'
  return ''
})
const visibleQuestions = computed(
  () => (activeRecord.value?.questions ?? []).filter((question) => !question.deleted),
)
const finalPreviewText = computed(() => preview.value?.final_text ?? '')
const identityReport = computed(() => preview.value?.identity ?? null)
const serviceView = computed(() => preview.value?.service ?? null)

let source: EventSource | null = null

function requestPayload(): InterviewInput | null {
  const config = selectedConfig.value
  const resume = store.resume
  if (!config || !resume) return null
  return {
    resume_id: versionsStore.selectedId ?? undefined,
    raw_revision: resume.rawRevision ?? 1,
    structure_revision: resume.structureRevision ?? 1,
    config_id: config.id,
    job_target_id: previewTargetId.value === '' ? null : previewTargetId.value,
    career_entry_ids: [...selectedEntryIds.value],
    include_unrecognized: includeUnrecognized.value,
    allowed_identity_ids: [...allowedIdentityIds.value],
    categories: [...selectedCategories.value],
    question_count: questionCount.value,
    supplementary_context: supplementaryContext.value,
    template_id: selectedTemplateId.value === '' ? null : selectedTemplateId.value,
  }
}

async function refreshPreview() {
  const request = requestPayload()
  if (!request) return
  if (!request.categories.length) {
    error.value = '请至少选择一个问题类别。'
    return
  }
  previewLoading.value = true
  try {
    preview.value = await previewInterview(request)
    error.value = ''
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法读取最终发送预览。'
  } finally {
    previewLoading.value = false
  }
}

async function load() {
  error.value = ''
  await store.load()
  configs.value = await listModelConfigs().catch(() => [])
  careerEntries.value = await listCareerEntries({ selectable_only: true }).catch(() => [])
  identityFields.value = await listIdentityFields().catch(() => [])
  templates.value = await listTemplates().catch(() => [])
  if (versionsStore.selectedId !== null) {
    await targetsStore.load(versionsStore.selectedId).catch(() => undefined)
  }
  records.value = await listInterviewRecords().catch(() => [])
}

onMounted(load)
onBeforeUnmount(() => source?.close())

watch(
  () => versionsStore.selectedId,
  async (versionId) => {
    if (versionId === null) return
    await targetsStore.load(versionId).catch(() => undefined)
    records.value = await listInterviewRecords().catch(() => records.value)
    if (!activeRecord.value) return
    // 切换版本后记录列表已刷新；打开中的记录保持原样（属于其来源版本）
  },
)

// 离散输入变化 → 重新获取服务端最终外发预览（补充上下文在发送前也会再刷一次）
watch(
  [
    selectedCategories,
    questionCount,
    previewTargetId,
    selectedEntryIds,
    includeUnrecognized,
    allowedIdentityIds,
    selectedTemplateId,
  ],
  () => {
    if (previewOpen.value && !task.value && !retryPreview.value) void refreshPreview()
  },
  { deep: true },
)

function resetPreviewInputs(from?: InterviewRecord | null) {
  const params = from?.generation_params
  selectedCategories.value = params?.categories?.length
    ? [...params.categories]
    : INTERVIEW_CATEGORIES.map((item) => item.value)
  questionCount.value = params?.question_count ?? 6
  previewTargetId.value = params?.job_target_id ?? ''
  selectedEntryIds.value = params?.career_entry_ids ? [...params.career_entry_ids] : []
  includeUnrecognized.value = Boolean(params?.include_unrecognized)
  allowedIdentityIds.value = params?.allowed_identity_ids ? [...params.allowed_identity_ids] : []
  supplementaryContext.value = params?.supplementary_context ?? ''
}

async function begin() {
  if (!canStart.value) {
    error.value = startHint.value || '无法发起面试准备。'
    return
  }
  resetPreviewInputs(null)
  task.value = null
  retryPreview.value = false
  error.value = ''
  status.value = ''
  preview.value = null
  previewOpen.value = true
  await refreshPreview()
}

async function beginRegenerateAll() {
  if (!activeRecord.value) return
  resetPreviewInputs(activeRecord.value)
  task.value = null
  retryPreview.value = false
  error.value = ''
  status.value = '已载入旧记录参数与补充上下文；请重新确认本次外发范围。'
  preview.value = null
  previewOpen.value = true
  await refreshPreview()
}

function cancelPreview() {
  source?.close()
  previewOpen.value = false
  retryPreview.value = false
  if (!task.value?.record) task.value = null
}

function beginWatchInterviewTask(created: InterviewTask) {
  task.value = created
  source?.close()
  source = new EventSource(interviewEventsUrl(created.task_id))
  source.addEventListener('status', (event) => {
    const update = JSON.parse((event as MessageEvent).data) as InterviewTask
    task.value = { ...task.value!, ...update }
    if (update.record) {
      status.value = update.record.type === 'interview_question' ? '题目新候选已生成，选择版本后生效。' : '面试准备记录已保存'
      void refreshRecords()
      if (update.record.id && update.record.type === 'interview_preparation') {
        void openRecord(update.record.id)
      } else if (activeRecord.value) {
        void openRecord(activeRecord.value.id)
      }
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
  const request = requestPayload()
  const config = selectedConfig.value
  if (!request || !config) return
  status.value = '正在创建面试准备任务…'
  try {
    await refreshPreview()
    if (!preview.value) return
    await confirmResumeOutbound(config.id)
    const created = await createInterviewTask(request)
    status.value = '正在生成面试准备…'
    retryPreview.value = false
    await startInterviewTask(created.task_id)
    beginWatchInterviewTask(created)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法创建面试准备任务。'
  }
}

async function confirmRetry() {
  const failedTask = task.value
  if (!failedTask) return
  status.value = '正在创建重试面试准备任务…'
  try {
    const retried = await retryInterviewTask(failedTask.task_id)
    retryPreview.value = false
    await startInterviewTask(retried.task_id)
    status.value = '正在生成面试准备…'
    beginWatchInterviewTask(retried)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法重试面试准备任务。'
    retryPreview.value = false
  }
}

async function cancelTask() {
  if (!task.value) return
  try {
    const cancelled = await cancelInterviewTask(task.value.task_id)
    task.value = { ...task.value, status: cancelled.status, error_category: '用户已取消' }
    source?.close()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '取消任务失败。'
  }
}

async function refreshRecords() {
  records.value = await listInterviewRecords().catch(() => records.value)
}

async function openRecord(recordId: string) {
  try {
    activeRecord.value = await getInterviewRecord(recordId)
    adviceDraft.value = activeRecord.value.advice_current ?? ''
    pendingDeleteQuestionId.value = null
    exportSelectedIds.value = (activeRecord.value.questions ?? [])
      .filter((question) => !question.deleted)
      .map((question) => question.id)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法打开面试记录。'
  }
}

function closeDetail() {
  activeRecord.value = null
}

async function changeStatus(value: string) {
  if (!activeRecord.value) return
  try {
    const updated = await updateInterviewRecordStatus(activeRecord.value.id, value as InterviewRecord['status'])
    activeRecord.value = { ...updated, questions: activeRecord.value.questions }
    status.value = `状态已更新为「${updated.status_label}」`
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '更新状态失败。'
  }
}

function openEditQuestion(question: InterviewQuestion) {
  const content = question.current_version?.content
  editQuestionId.value = question.id
  editForm.value = {
    question: content?.question ?? '',
    star_points: (content?.star_points ?? []).join('\n'),
    reference_answer: content?.reference_answer ?? '',
  }
  editQuestionOpen.value = true
}

async function saveQuestionEdit() {
  if (!activeRecord.value || editQuestionId.value === null) return
  try {
    await editInterviewQuestion(activeRecord.value.id, editQuestionId.value, {
      question: editForm.value.question,
      star_points: editForm.value.star_points.split('\n').map((line) => line.trim()).filter(Boolean),
      reference_answer: editForm.value.reference_answer,
    })
    editQuestionOpen.value = false
    await openRecord(activeRecord.value.id)
    status.value = '题目已编辑，生成原文与输入快照保持不变。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '编辑题目失败。'
  }
}

async function confirmDeleteQuestion() {
  if (!activeRecord.value || pendingDeleteQuestionId.value === null) return
  try {
    await deleteInterviewQuestion(activeRecord.value.id, pendingDeleteQuestionId.value)
    pendingDeleteQuestionId.value = null
    await openRecord(activeRecord.value.id)
    status.value = '题目已删除，可在编辑历史中恢复。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '删除题目失败。'
  }
}

async function regenerateQuestion(question: InterviewQuestion) {
  if (!activeRecord.value) return
  status.value = '正在创建单题重生成任务…'
  error.value = ''
  try {
    const created = await regenerateInterviewQuestion(activeRecord.value.id, question.id)
    await startInterviewTask(created.task_id)
    status.value = '正在重新生成该题目…'
    beginWatchInterviewTask(created)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '单题重生成失败。'
  }
}

async function changeVersion(question: InterviewQuestion, event: Event) {
  if (!activeRecord.value) return
  const value = Number((event.target as HTMLSelectElement).value)
  if (!value || value === question.current_version?.id) return
  try {
    await selectInterviewQuestionVersion(activeRecord.value.id, question.id, value)
    await openRecord(activeRecord.value.id)
    status.value = '当前题目版本已更新。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '选择版本失败。'
  }
}

async function saveAdvice() {
  if (!activeRecord.value) return
  try {
    await editInterviewAdvice(activeRecord.value.id, adviceDraft.value)
    await openRecord(activeRecord.value.id)
    status.value = '准备建议已编辑，原始模型建议保持不变。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '编辑准备建议失败。'
  }
}

async function openHistory() {
  if (!activeRecord.value) return
  try {
    historyEntries.value = await listInterviewRecordHistory(activeRecord.value.id)
    historyOpen.value = true
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取编辑历史失败。'
  }
}

async function restoreHistory(entry: InterviewHistoryEntry) {
  if (!activeRecord.value) return
  try {
    await restoreInterviewRecordHistory(activeRecord.value.id, entry.id)
    await openRecord(activeRecord.value.id)
    historyEntries.value = await listInterviewRecordHistory(activeRecord.value.id)
    status.value = '历史状态已恢复。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '恢复历史失败。'
  }
}

function handbookText(record: InterviewRecord): string {
  const lines: string[] = []
  lines.push('面试准备手册')
  lines.push(`简历版本：${record.resume_name ?? '（已删除的简历版本）'}`)
  lines.push(`状态：${record.status_label}`)
  if (record.target_snapshot) lines.push(`岗位目标：${record.target_snapshot.position_name}`)
  lines.push('')
  if (record.advice_current) {
    lines.push('准备建议')
    lines.push(record.advice_current)
    lines.push('')
  }
  for (const [index, question] of visibleQuestions.value.entries()) {
    const content = question.current_version?.content
    if (!content) continue
    lines.push(`${index + 1}. [${question.category_label}] ${content.question}`)
    if (content.star_points.length) {
      lines.push('STAR 要点：')
      for (const point of content.star_points) lines.push(`- ${point}`)
    }
    lines.push(`参考回答：${content.reference_answer}`)
    if (content.needs_more_info) lines.push('待补充：输入资料不足，未补造事实。')
    lines.push('')
  }
  return lines.join('\n').trim()
}

async function copyHandbook() {
  if (!activeRecord.value) return
  try {
    await navigator.clipboard.writeText(handbookText(activeRecord.value))
    status.value = '面试手册已复制到剪贴板。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '复制失败。'
  }
}

function openExport() {
  if (!activeRecord.value) return
  exportSelectedIds.value = visibleQuestions.value.map((question) => question.id)
  exportFormat.value = 'md'
  exportIncludeMeta.value = true
  exportOpen.value = true
}

async function confirmExport() {
  if (!activeRecord.value) return
  try {
    const blob = await fetchInterviewHandbookExport({
      record_id: activeRecord.value.id,
      format: exportFormat.value,
      question_ids: exportSelectedIds.value,
      include_source_meta: exportIncludeMeta.value,
    })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `offresume-interview.${exportFormat.value}`
    anchor.click()
    URL.revokeObjectURL(url)
    exportOpen.value = false
    status.value = '面试手册已导出。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '导出失败。'
  }
}

function toggleExportQuestion(questionId: number) {
  const index = exportSelectedIds.value.indexOf(questionId)
  if (index >= 0) exportSelectedIds.value.splice(index, 1)
  else exportSelectedIds.value.push(questionId)
}

async function confirmDeleteRecord() {
  if (!activeRecord.value) return
  try {
    await deleteInterviewRecord(activeRecord.value.id)
    deleteRecordOpen.value = false
    activeRecord.value = null
    await refreshRecords()
    status.value = '面试记录及其题目版本、编辑历史与输入快照已删除。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '删除面试记录失败。'
  }
}

function staleLabel(record: InterviewRecord): string {
  const parts: string[] = []
  if (record.input_stale) parts.push('基于旧内容')
  if (record.target_stale) parts.push('基于旧目标')
  return parts.join(' · ')
}

function questionCountLabel(record: InterviewRecord): number {
  return record.generation_params.question_count ?? visibleQuestions.value.length
}
</script>

<template>
  <div class="stack" data-od-id="page-interview">
    <header v-if="!activeRecord" class="page-head">
      <div class="eyebrow">OFFRESUME / INTERVIEW PREP</div>
      <h1>面试准备</h1>
      <p class="page-lead">
        基于当前有效结构化简历、明确选择的已核实职业档案条目与可选岗位目标生成面试手册：高频问题、每题 STAR
        要点与参考回答、岗位专业问题与准备建议。未识别内容默认不发送，身份信息默认过滤并按次逐字段放行。
      </p>
      <p class="page-note">
        资料不足的题目生成「待补充」占位而不补造事实；用户编辑不改写原始模型结果与输入快照。
      </p>
    </header>

    <div v-if="status" role="status" class="status-bar status-ok">{{ status }}</div>
    <div v-if="error" role="alert" class="status-bar status-err" data-testid="interview-error">{{ error }}</div>

    <section v-if="!store.loading && !activeRecord" class="panel" data-od-id="panel-interview-start">
      <div class="panel-head">
        <h2>发起面试准备</h2>
        <span class="tag tag-accent">SSE 流式</span>
      </div>
      <div class="panel-body stack-sm">
        <dl class="kv">
          <dt>接收服务</dt>
          <dd class="mono">{{ selectedConfig?.base_url || '尚未选择模型配置' }}</dd>
          <dt>发送范围</dt>
          <dd>当前结构化简历、显式选择的已核实档案条目、可选岗位目标、用户补充上下文与按次放行的身份字段。</dd>
        </dl>
        <p class="xs muted">问题类别与数量在发起对话框中选择；未识别内容需主动勾选才会发送。</p>
        <p v-if="startHint" class="small muted">{{ startHint }}</p>
        <div class="row-between">
          <span v-if="records.length" class="xs muted">已有 {{ records.length }} 条独立面试准备记录；整份重新生成创建新记录，不覆盖旧记录。</span>
          <el-button type="primary" data-testid="start-interview-button" :disabled="!canStart" style="margin-left: auto" @click="begin">发起面试准备</el-button>
        </div>
      </div>
    </section>

    <section v-if="activeRecord" aria-label="面试准备记录详情" class="stack" data-od-id="page-interview-detail">
      <header class="page-head">
        <div class="eyebrow">OFFRESUME / INTERVIEW RECORD</div>
        <div class="row-between">
          <h1>面试准备记录 · {{ activeRecord.target_snapshot?.position_name || '通用面试准备' }}</h1>
          <el-button @click="closeDetail">返回列表</el-button>
        </div>
        <div class="row mt-3">
          <span class="xs muted">{{ activeRecord.created_at.slice(0, 19).replace('T', ' ') }}<span v-if="activeRecord.resume_name"> · 版本：{{ activeRecord.resume_name }}</span></span>
          <span v-if="staleLabel(activeRecord)" class="tag tag-warn" data-testid="interview-record-stale">{{ staleLabel(activeRecord) }}</span>
        </div>
        <div class="head-actions">
          <div class="row">
            <label class="xs muted" for="interview-status-select">准备状态</label>
            <select
              id="interview-status-select"
              class="select"
              style="width: auto"
              data-testid="interview-status-select"
              :value="activeRecord.status"
              @change="changeStatus(($event.target as HTMLSelectElement).value)"
            >
              <option v-for="option in INTERVIEW_STATUS_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
          </div>
          <el-button size="small" data-testid="interview-history-button" @click="openHistory">编辑历史</el-button>
          <el-button size="small" data-testid="interview-export-button" @click="openExport">导出</el-button>
          <el-button size="small" data-testid="interview-regenerate-all" @click="beginRegenerateAll">整份重新生成</el-button>
          <el-button size="small" data-testid="interview-record-delete" @click="deleteRecordOpen = true">删除记录</el-button>
        </div>
      </header>

      <div class="panel" data-od-id="panel-interview-advice">
        <div class="panel-head">
          <h2>准备建议</h2>
          <el-button size="small" data-testid="interview-advice-edit" @click="adviceDraft = activeRecord.advice_current ?? ''">编辑建议</el-button>
        </div>
        <div class="panel-body stack-sm">
          <div class="panel-inner">
            <p class="small" data-testid="interview-advice-text">{{ activeRecord.advice_current || '（无）' }}</p>
            <p v-if="activeRecord.advice_original && activeRecord.advice_current !== activeRecord.advice_original" class="xs muted mt-2">
              原始模型建议保持不变：{{ activeRecord.advice_original }}
            </p>
          </div>
          <div class="row" style="align-items: flex-start">
            <textarea
              v-model="adviceDraft"
              rows="3"
              class="textarea grow"
              aria-label="准备建议内容"
              data-testid="interview-advice-textarea"
            ></textarea>
            <el-button type="primary" size="small" data-testid="interview-advice-save" @click="saveAdvice">保存建议</el-button>
          </div>
        </div>
      </div>

      <section class="stack-sm" data-od-id="list-interview-questions">
        <div class="row-between">
          <span class="field-label">题目（{{ visibleQuestions.length }}）</span>
          <span class="xs muted">单题重生成在原记录中产生新候选版本，须显式选择后生效</span>
        </div>
        <ul aria-label="面试题目列表">
          <li
            v-for="(question, index) in visibleQuestions"
            :key="question.id"
            class="list-row"
            style="display: block"
            data-testid="interview-question-item"
          >
            <div class="row-between">
              <div class="list-title">
                <span class="mono">{{ index + 1 }}</span>
                <span class="tag tag-noicon">{{ question.category_label }}</span>
                <span v-if="question.current_version?.content.needs_more_info" class="tag tag-warn" data-testid="interview-needs-more">待补充</span>
              </div>
              <div class="row">
                <label class="xs muted" :for="`version-${question.id}`">当前版本</label>
                <select
                  :id="`version-${question.id}`"
                  class="select"
                  style="width: auto; min-height: 36px"
                  data-testid="interview-version-select"
                  :value="question.current_version?.id ?? ''"
                  @change="changeVersion(question, $event)"
                >
                  <option v-for="version in question.versions" :key="version.id" :value="version.id">
                    v{{ version.seq }} · {{ version.source === 'model' ? '模型生成' : '用户编辑' }}
                  </option>
                </select>
              </div>
            </div>
            <p class="mt-2" style="font-weight: 700" data-testid="interview-question-text">
              {{ question.current_version?.content.question }}
            </p>
            <div class="grid-2 mt-3">
              <div>
                <div class="field-label mb-2">STAR 要点</div>
                <ul class="bullets">
                  <li v-for="(point, pointIndex) in question.current_version?.content.star_points" :key="`point-${pointIndex}`">{{ point }}</li>
                </ul>
              </div>
              <div>
                <div class="field-label mb-2">参考回答</div>
                <p class="small dim" style="white-space: pre-wrap" data-testid="interview-question-answer">
                  {{ question.current_version?.content.reference_answer }}
                </p>
              </div>
            </div>
            <div class="list-actions mt-3">
              <el-button size="small" data-testid="interview-question-edit" @click="openEditQuestion(question)">编辑</el-button>
              <el-button size="small" data-testid="interview-question-regen" @click="regenerateQuestion(question)">单题重生成</el-button>
              <el-button size="small" type="danger" plain data-testid="interview-question-delete" @click="pendingDeleteQuestionId = question.id">
                删除
              </el-button>
            </div>
            <div v-if="pendingDeleteQuestionId === question.id" class="row mt-2">
              <span class="xs" style="color: var(--danger)">删除后可在编辑历史中恢复。</span>
              <el-button size="small" type="danger" data-testid="interview-question-delete-confirm" @click="confirmDeleteQuestion">确认删除</el-button>
              <el-button size="small" @click="pendingDeleteQuestionId = null">取消</el-button>
            </div>
          </li>
        </ul>
        <p v-if="!visibleQuestions.length" class="small muted">没有可显示的题目。</p>
      </section>
    </section>

    <section v-if="!activeRecord" class="panel" data-od-id="list-interview-records">
      <div class="panel-head">
        <h2>面试准备记录</h2>
      </div>
      <div class="panel-body">
        <div v-if="!records.length" class="empty">尚无面试准备记录。</div>
        <ul v-else aria-label="面试准备记录列表">
          <li
            v-for="record in records"
            :key="record.id"
            class="list-row"
            data-testid="interview-record-item"
          >
            <div class="grow">
              <p class="list-meta">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span>
              </p>
              <div class="list-title">
                <span>{{ record.target_snapshot?.position_name || '通用面试准备' }}</span>
                <span class="tag" :class="record.status === 'ready' ? 'tag-ok' : 'tag-warn'">状态：{{ record.status_label }}</span>
                <span v-if="staleLabel(record)" class="tag tag-warn" data-testid="interview-record-stale">{{ staleLabel(record) }}</span>
              </div>
              <p class="small dim">问题数量上限 {{ questionCountLabel(record) }} · 原始文本版本 {{ record.raw_revision }}</p>
            </div>
            <div class="list-actions">
              <el-button size="small" type="primary" plain :data-testid="`interview-open-record-${record.id}`" @click="openRecord(record.id)">
                打开
              </el-button>
            </div>
          </li>
        </ul>
        <p class="xs muted mt-3">面试记录独立保存输入快照；来源简历、档案或岗位变化后旧记录保留并标记基于旧内容。</p>
      </div>
    </section>

    <!-- 发送前预览与任务对话框 -->
    <el-dialog v-model="previewOpen" title="确认面试准备" width="min(820px, 94vw)" :close-on-click-modal="false" data-testid="interview-preview-dialog">
      <template v-if="!task?.record && retryPreview">
        <p class="small dim">重试将创建新的面试准备任务，原任务状态保留不变。</p>
        <p class="small dim mt-3">重试使用的输入（来自原任务快照）：</p>
        <pre class="pre mt-2">{{ task?.input_snapshot?.final_text || '（原任务未保留输入快照）' }}</pre>
        <p class="small dim mt-3">重试使用的模型配置（当前选定）：</p>
        <p class="small dim mt-1">
          {{ selectedConfig?.base_url || '未选择模型配置' }}（模型：{{ selectedConfig?.model_name || '未知' }}，配置版本 {{ selectedConfig?.config_revision ?? '未知' }}）
        </p>
        <p v-if="task?.params?.template_snapshot" class="small dim mt-2" data-testid="interview-retry-template">
          模板快照：{{ (task.params.template_snapshot as { template_name?: string }).template_name ?? '（无名称）' }}
        </p>
        <p class="small dim mt-3">重试重放固定快照与参数，不使用当前简历内容重新生成。</p>
      </template>
      <template v-else-if="!task?.record">
        <div class="panel-inner" data-testid="interview-service">
          <p class="small" style="font-weight: 600">接收服务</p>
          <p class="small dim mt-1">名称：{{ serviceView?.name || selectedConfig?.name || '未知' }}</p>
          <p class="small dim">Base URL：{{ serviceView?.base_url || selectedConfig?.base_url || '未知' }}</p>
          <p class="small dim">模型：{{ serviceView?.model_name || selectedConfig?.model_name || '未知' }}</p>
          <p class="xs muted mt-2">模型服务政策与潜在费用由配置服务方决定；发送内容只用于本次面试准备，不会写回简历或档案。</p>
        </div>

        <div class="panel-inner mt-3" data-testid="interview-fact-constraints">
          <p class="small" style="font-weight: 600">事实与隐私约束（优先于模板规则）</p>
          <ul class="bullets mt-1">
            <li v-for="line in preview?.fact_constraints ?? []" :key="line">{{ line }}</li>
          </ul>
        </div>
        <p v-if="preview?.template" class="small dim mt-2" data-testid="interview-preview-template">
          模板：{{ preview.template.template_name }}（快照于 {{ preview.template.snapshot_at }} 钉入任务）
        </p>

        <div class="grid-2 mt-4">
          <div>
            <p class="field-label mb-2">问题类别（可多选）</p>
            <div>
              <el-checkbox
                v-for="category in INTERVIEW_CATEGORIES"
                :key="category.value"
                :model-value="selectedCategories.includes(category.value)"
                :data-testid="`interview-category-${category.value}`"
                @change="
                  selectedCategories.includes(category.value)
                    ? selectedCategories = selectedCategories.filter((item) => item !== category.value)
                    : selectedCategories = [...selectedCategories, category.value]
                "
              >
                {{ category.label }}
              </el-checkbox>
            </div>
          </div>
          <div class="stack-sm">
            <div class="field">
              <label for="interview-question-count">问题数量上限</label>
              <input
                id="interview-question-count"
                v-model.number="questionCount"
                type="number"
                min="1"
                max="50"
                class="input"
                data-testid="interview-question-count"
              />
            </div>
            <div class="field">
              <label for="interview-job-target">岗位目标（可选）</label>
              <select
                id="interview-job-target"
                v-model="previewTargetId"
                class="select"
                data-testid="interview-job-target"
              >
                <option value="">通用面试准备（不绑定岗位）</option>
                <option v-for="target in targetsStore.targets" :key="target.id" :value="target.id">
                  {{ target.position_name }}{{ target.company ? `（${target.company}）` : '' }}
                </option>
              </select>
            </div>
          </div>
        </div>

        <div class="mt-4">
          <p class="field-label mb-2">已核实职业档案条目（可多选，仅已核实可选）</p>
          <p v-if="!careerEntries.length" class="small muted">暂无已核实档案条目；可在「职业档案」中核实后选择。</p>
          <div>
            <el-checkbox
              v-for="entry in careerEntries"
              :key="entry.id"
              :model-value="selectedEntryIds.includes(entry.id)"
              data-testid="interview-career-entry"
              @change="
                selectedEntryIds.includes(entry.id)
                  ? selectedEntryIds = selectedEntryIds.filter((item) => item !== entry.id)
                  : selectedEntryIds = [...selectedEntryIds, entry.id]
              "
            >
              {{ entry.title || entry.org || `条目 ${entry.id}` }}
            </el-checkbox>
          </div>
        </div>

        <div class="mt-4">
          <p class="field-label mb-2">直接身份信息（默认过滤，按次逐字段放行）</p>
          <div class="row">
            <el-checkbox
              v-for="field in identityFields"
              :key="field.id"
              :model-value="allowedIdentityIds.includes(field.id)"
              data-testid="interview-identity-field"
              @change="
                allowedIdentityIds.includes(field.id)
                  ? allowedIdentityIds = allowedIdentityIds.filter((item) => item !== field.id)
                  : allowedIdentityIds = [...allowedIdentityIds, field.id]
              "
            >
              {{ field.label || field.kind }}
            </el-checkbox>
          </div>
          <p v-if="!identityFields.length" class="small muted">暂无身份资料字段。</p>
          <p class="small dim mt-2" data-testid="interview-identity-report">
            <template v-if="identityReport">
              本次过滤结果：放行 {{ identityReport.released.length }} 个字段 · 过滤 {{ identityReport.filtered.length }} 个字段
              <span
                v-for="field in identityReport.fields.filter((item) => item.released || item.filtered)"
                :key="field.id"
                class="tag"
                style="margin-left: 8px"
                :class="field.released ? 'tag-ok' : 'tag-info'"
              >{{ field.label }}：{{ field.released ? '已放行' : '已过滤' }}</span>
            </template>
            <template v-else>正在读取过滤结果…</template>
          </p>
        </div>

        <div class="mt-4">
          <div class="field">
            <label for="interview-supplementary">用户补充上下文（可选）</label>
            <textarea
              id="interview-supplementary"
              v-model="supplementaryContext"
              rows="3"
              class="textarea"
              placeholder="补充面试官已知的信息、公司背景或个人注意事项（只写事实）"
              data-testid="interview-supplementary"
            ></textarea>
          </div>
        </div>

        <div class="mt-4">
          <div class="field">
            <label for="interview-template-select">自定义模板（可选，一次最多一个）</label>
            <select
              id="interview-template-select"
              v-model="selectedTemplateId"
              class="select"
              data-testid="interview-template-select"
            >
              <option value="">不使用模板</option>
              <option v-for="template in templates.filter((item) => item.enabled)" :key="template.id" :value="template.id">
                {{ template.name }}
              </option>
            </select>
          </div>
        </div>

        <el-checkbox v-model="includeUnrecognized" class="mt-3" data-testid="interview-include-unrecognized">
          本次发送未识别内容（默认不发送）
        </el-checkbox>

        <p class="field-label mt-4">实际发送文本预览：</p>
        <p v-if="previewLoading" class="small muted mt-2">正在读取最终发送预览…</p>
        <pre v-else class="pre cn mt-2" data-testid="interview-final-text">{{ finalPreviewText }}</pre>
        <el-button size="small" class="mt-2" data-testid="interview-refresh-preview" :disabled="previewLoading" @click="refreshPreview">
          刷新预览
        </el-button>

        <p v-if="task?.status" class="small dim mt-3" data-testid="interview-task-status">任务状态：{{ task.status }}</p>
        <p v-if="task?.error_category" role="alert" class="status-bar status-err mt-3" data-testid="interview-task-error">{{ task.error_category }}</p>
      </template>
      <template v-else>
        <p class="small dim" data-testid="interview-success">
          {{ task?.record?.type === 'interview_question' ? '单题新候选已生成；在题目上选择版本后才会成为当前内容。' : '面试准备记录已保存，包含输入快照、岗位目标快照与生成参数。' }}
        </p>
        <p class="small dim mt-3">可打开记录查看题目、编辑手册、单题重生成或导出。</p>
      </template>
      <template #footer>
        <template v-if="retryPreview && !task?.record">
          <el-button data-testid="interview-retry-cancel" @click="retryPreview = false">返回</el-button>
          <el-button type="primary" data-testid="interview-confirm-retry" @click="confirmRetry">确认重试</el-button>
        </template>
        <template v-else-if="!task?.record && task">
          <el-button v-if="task.status === 'failed'" type="primary" data-testid="interview-retry" @click="retryPreview = true">重试</el-button>
          <el-button data-testid="interview-cancel-task" @click="cancelTask">取消任务</el-button>
        </template>
        <template v-else-if="task?.record">
          <el-button data-testid="interview-close-success" @click="cancelPreview">关闭</el-button>
          <el-button
            v-if="task.record.type === 'interview_preparation'"
            type="primary"
            data-testid="interview-open-after-success"
            @click="
              cancelPreview();
              openRecord(task.record!.id);
            "
          >
            查看记录
          </el-button>
        </template>
        <template v-else>
          <el-button @click="cancelPreview">关闭</el-button>
        </template>
        <el-button
          v-if="!task?.record && !task && !retryPreview"
          type="primary"
          data-testid="interview-confirm-send"
          :disabled="previewLoading"
          @click="confirmSend"
        >
          确认并发送
        </el-button>
      </template>
    </el-dialog>

    <!-- 编辑题目 -->
    <el-dialog v-model="editQuestionOpen" title="编辑题目" width="min(720px, 92vw)" :close-on-click-modal="false" data-testid="interview-edit-dialog">
      <div class="stack-sm">
        <div class="field">
          <label for="interview-edit-question">题干</label>
          <textarea id="interview-edit-question" v-model="editForm.question" rows="2" class="textarea" data-testid="interview-edit-question"></textarea>
        </div>
        <div class="field">
          <label for="interview-edit-star">STAR 要点（每行一条）</label>
          <textarea id="interview-edit-star" v-model="editForm.star_points" rows="4" class="textarea" data-testid="interview-edit-star"></textarea>
        </div>
        <div class="field">
          <label for="interview-edit-answer">参考回答</label>
          <textarea id="interview-edit-answer" v-model="editForm.reference_answer" rows="4" class="textarea" data-testid="interview-edit-answer"></textarea>
        </div>
        <p class="xs muted">编辑生成新的用户版本；原始模型版本与输入快照保持不变。</p>
      </div>
      <template #footer>
        <el-button data-testid="interview-edit-cancel" @click="editQuestionOpen = false">取消</el-button>
        <el-button type="primary" data-testid="interview-edit-save" @click="saveQuestionEdit">保存编辑</el-button>
      </template>
    </el-dialog>

    <!-- 编辑历史 -->
    <el-dialog v-model="historyOpen" title="编辑历史" width="min(720px, 92vw)" data-testid="interview-history-dialog">
      <p v-if="!historyEntries.length" class="small muted">尚无编辑历史。</p>
      <ul v-else aria-label="编辑历史列表">
        <li
          v-for="entry in [...historyEntries].reverse()"
          :key="entry.id"
          class="list-row"
          data-testid="interview-history-item"
        >
          <div class="grow">
            <p class="small" style="font-weight: 600">{{ entry.summary }}</p>
            <p class="xs muted">{{ entry.created_at.slice(0, 19).replace('T', ' ') }} · {{ entry.action }}</p>
          </div>
          <el-button size="small" :data-testid="`interview-history-restore-${entry.id}`" @click="restoreHistory(entry)">恢复此状态</el-button>
        </li>
      </ul>
      <template #footer>
        <el-button data-testid="interview-history-close" @click="historyOpen = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 导出 -->
    <el-dialog v-model="exportOpen" title="导出面试手册" width="min(720px, 92vw)" data-testid="interview-export-dialog">
      <div class="stack-sm">
        <div class="field">
          <label for="interview-export-format">导出格式</label>
          <select id="interview-export-format" v-model="exportFormat" class="select" data-testid="interview-export-format">
            <option value="txt">纯文本</option>
            <option value="md">Markdown</option>
            <option value="pdf">PDF</option>
            <option value="docx">Word</option>
          </select>
        </div>
        <div>
          <p class="field-label mb-2">选择导出的题目</p>
          <div class="stack-sm">
            <label
              v-for="(question, index) in visibleQuestions"
              :key="question.id"
              class="check"
            >
              <input
                type="checkbox"
                :checked="exportSelectedIds.includes(question.id)"
                :data-testid="`interview-export-question-${question.id}`"
                @change="toggleExportQuestion(question.id)"
              />
              {{ index + 1 }}. {{ question.current_version?.content.question }}
            </label>
          </div>
        </div>
        <el-checkbox v-model="exportIncludeMeta" data-testid="interview-export-include-meta">包含来源标识（简历版本、状态、岗位目标）</el-checkbox>
        <p class="xs muted">导出只包含选定面试内容与必要标识；待补充占位不会被隐藏。</p>
        <el-button size="small" data-testid="interview-copy-handbook" @click="copyHandbook">复制全文</el-button>
      </div>
      <template #footer>
        <el-button data-testid="interview-export-cancel" @click="exportOpen = false">取消</el-button>
        <el-button type="primary" data-testid="interview-export-confirm" @click="confirmExport">导出</el-button>
      </template>
    </el-dialog>

    <!-- 删除记录确认 -->
    <el-dialog v-model="deleteRecordOpen" title="删除面试准备记录" width="min(560px, 92vw)" :close-on-click-modal="false" data-testid="interview-delete-dialog">
      <p class="small">删除后将一并删除：</p>
      <ul class="bullets mt-2">
        <li>{{ visibleQuestions.length }} 道题目的全部版本</li>
        <li>该记录的全部编辑历史</li>
        <li>该记录的输入快照与岗位目标快照</li>
      </ul>
      <p class="small mt-2" style="color: var(--danger)">此操作不可恢复；来源简历与职业档案条目不会被删除。</p>
      <template #footer>
        <el-button data-testid="interview-record-delete-cancel" @click="deleteRecordOpen = false">取消</el-button>
        <el-button type="danger" data-testid="interview-record-delete-confirm" @click="confirmDeleteRecord">确认删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>
