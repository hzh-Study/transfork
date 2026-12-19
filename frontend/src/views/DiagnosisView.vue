<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useResumeStore } from '../stores/resume'
import { cancelDiagnosisTask, createDiagnosisTask, diagnosisEventsUrl, getCurrentResumeSnapshot, getDiagnosisTask, listDiagnosisRecords, previewDiagnosis, retryDiagnosisTask, startDiagnosisTask } from '../domain/diagnosis-api'
import type { DiagnosisInputSnapshot, DiagnosisRecord, DiagnosisTask } from '../domain/diagnosis-api'
import { confirmResumeOutbound, listModelConfigs } from '../domain/model-config-api'
import type { ModelConfig } from '../domain/model-config-api'

const store = useResumeStore()
const configs = ref<ModelConfig[]>([])
const records = ref<DiagnosisRecord[]>([])
const open = ref(false)
const allowIdentityInfo = ref(false)
const task = ref<DiagnosisTask | null>(null)
const status = ref('')
const error = ref('')
const finalPreview = ref('')
const taskStatus = ref('')
const expectedOverall = computed<number | null>(() => {
  const dimensions = task.value?.record?.diagnosis.dimensions ?? []
  if (dimensions.length !== 3 || dimensions.some((dimension) => dimension.status === 'insufficient' || dimension.score === null)) return null
  return Math.round(dimensions.reduce((sum, dimension) => sum + (dimension.score ?? 0), 0) / 3)
})
const overallIsValid = computed(() => {
  const diagnosis = task.value?.record?.diagnosis
  if (!diagnosis) return true
  if (expectedOverall.value === null) return diagnosis.overall_score === null
  return diagnosis.overall_score === expectedOverall.value
})
let source: EventSource | null = null
const retryPreview = ref(false)
const selectedConfig = computed(() => configs.value.find((config) => config.is_selected))
const canStart = computed(() => Boolean(store.resume && !store.isStale && store.saveStatus === 'saved' && store.resume.parseStatus === 'parsed' && selectedConfig.value))
const sortedIssues = computed(() => {
  const order = { high: 0, medium: 1, low: 2 } as const
  return [...(task.value?.record?.diagnosis.issues ?? [])].sort((a, b) => order[a.priority] - order[b.priority])
})
const priorityLabels = { high: '高', medium: '中', low: '低' } as const

function filterIdentityInfo(text: string): string {
  if (allowIdentityInfo.value) return text
  return text
    .replace(/\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b/gi, '[已过滤身份信息]')
    .replace(/(?<!\d)(?:\+?\d[\d ()-]{7,}\d)(?!\d)/g, '[已过滤身份信息]')
    .replace(/^\s*(?:姓名|联系电话|手机|电话|邮箱|电子邮件|住址|家庭住址|地址)\s*[：:]\s*.*$/gim, '[已过滤身份信息]')
}

function refreshSnapshotPreview(): string {
  if (!store.resume) return ''
  const sections = store.resume.sections.map((section) => `## ${section.title}\n${section.entries.map(filterIdentityInfo).join('\n\n')}`).join('\n\n')
  const fragments = store.resume.unrecognizedSegments.map((fragment) => `## 未识别内容\n${filterIdentityInfo(fragment)}`)
  return [sections, ...fragments].filter(Boolean).join('\n\n')
}


async function load() {
  error.value = ''
  await store.load()
  configs.value = await listModelConfigs().catch(() => [])
  records.value = await listDiagnosisRecords().catch(() => [])
}

onMounted(load)
onBeforeUnmount(() => source?.close())

async function begin() {
  if (!canStart.value) {
    error.value = '请先保存当前结构化简历并选择模型配置；过期、未保存或解析失败内容不能发起诊断。'
    return
  }
  allowIdentityInfo.value = false
  task.value = null
  error.value = ''
  status.value = ''
  retryPreview.value = false
  open.value = true
  finalPreview.value = refreshSnapshotPreview()
}

function cancel() {
  source?.close()
  open.value = false
  task.value = null
  retryPreview.value = false
}

function beginWatchDiagnosisTask(created: DiagnosisTask) {
  task.value = created
  taskStatus.value = 'running'
  source?.close()
  source = new EventSource(diagnosisEventsUrl(created.task_id))
  source.addEventListener('status', (event) => {
    const update = JSON.parse((event as MessageEvent).data) as DiagnosisTask
    taskStatus.value = update.status
    task.value = { ...task.value!, ...update }
    if (update.record) status.value = '诊断记录已保存'
    if (update.error_category) error.value = update.error_category
    if (['succeeded', 'failed', 'cancelled', 'timeout'].includes(update.status)) source?.close()
  })
  source.onerror = () => {
    taskStatus.value = 'disconnected'
    task.value = { ...task.value!, status: 'disconnected', error_category: '连接中断，可重新连接同一诊断任务。' }
    error.value = '连接中断；任务已保留，可重新连接同一任务，不会自动重新提交请求。'
    source?.close()
  }
}

async function confirm() {
  const config = selectedConfig.value
  const resume = store.resume
  if (!config || !resume) return
  status.value = '正在创建诊断任务…'
  try {
    const previewResponse = await getCurrentResumeSnapshot()
    const previewResume = previewResponse.resume
    if (!previewResume || previewResume.isStale || previewResume.rawRevision !== resume.rawRevision) {
      throw new Error('当前简历版本已变化或过期，请重新加载后再诊断。')
    }
    const request = {
      resume_id: 1,
      raw_revision: resume.rawRevision ?? 1,
      structure_revision: resume.structureRevision ?? 1,
      config_id: config.id,
      allow_identity_info: allowIdentityInfo.value,
    }
    const preview = await previewDiagnosis(request)
    finalPreview.value = JSON.stringify(preview.input_snapshot, null, 2)
    await confirmResumeOutbound(config.id)
    configs.value = configs.value.map((item) => item.id === config.id ? { ...item, ...config } : item)
    const created = await createDiagnosisTask(request)
    status.value = '正在诊断当前结构化简历…'
    retryPreview.value = false
    await startDiagnosisTask(created.task_id)
    beginWatchDiagnosisTask(created)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法创建诊断任务。'
  }
}

function openRetryPreview() {
  retryPreview.value = true
}

function cancelRetryPreview() {
  retryPreview.value = false
}

async function confirmRetry() {
  const failedTask = task.value
  if (!failedTask) return
  status.value = '正在创建重试诊断任务…'
  try {
    const retried = await retryDiagnosisTask(failedTask.task_id)
    retryPreview.value = false
    await startDiagnosisTask(retried.task_id)
    status.value = '正在诊断当前结构化简历…'
    beginWatchDiagnosisTask(retried)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法重试诊断任务。'
    retryPreview.value = false
  }
}

function retrySnapshotText(snapshot: DiagnosisInputSnapshot | undefined | null): string {
  if (!snapshot) return '（原任务未保留输入快照）'
  const sections = Array.isArray(snapshot.sections) ? snapshot.sections : []
  const lines: string[] = []
  for (const section of sections) {
    lines.push(`## ${section.title || section.type}`)
    lines.push(...section.entries)
    lines.push('')
  }
  const segments = Array.isArray(snapshot.unrecognized_segments) ? snapshot.unrecognized_segments : []
  if (segments.length) {
    lines.push('## 未识别内容')
    lines.push(...segments)
  }
  return lines.join('\n').trim() || JSON.stringify(snapshot, null, 2)
}

async function recover() {
  const latest = records.value[0]
  if (!latest?.task_id) return
  try {
    task.value = await getDiagnosisTask(latest.task_id)
    open.value = true
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '无法恢复诊断任务。' }
}

async function cancelTask() {
  if (!task.value) return
  try {
    const cancelled = await cancelDiagnosisTask(task.value.task_id)
    task.value = { ...task.value, ...cancelled, error_category: cancelled.error_category ?? '用户已取消' }
    source?.close()
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '取消任务失败。' }
}
</script>

<template>
  <main class="mx-auto min-h-screen max-w-6xl px-5 py-12 sm:px-8">
    <header class="mb-8 border-b border-slate-200 pb-6">
      <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
      <h1 class="text-3xl font-semibold tracking-tight text-slate-900">全文诊断</h1>
      <p class="mt-2 max-w-3xl text-slate-600">诊断当前结构化简历和未识别内容。评分、优先级和建议基于发送内容，是辅助判断，不是招聘结果预测。</p>
      <p class="mt-4 text-sm text-slate-500">评分依据：结构完整性、内容量化程度、语言专业性；实际缺少内容按可观察标准评估，只有无法判断时标为“信息不足”，任一维度信息不足时不计算综合分。</p>
    </header>

    <p v-if="status" role="status" class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{{ status }}</p>
    <p v-if="error" role="alert" class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900">{{ error }}</p>

    <section v-if="!store.loading" class="mb-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div class="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 class="text-lg font-semibold text-slate-900">发起全文诊断</h2>
          <p class="mt-1 text-sm text-slate-600">接收服务：{{ selectedConfig?.base_url || '尚未选择模型配置' }}</p>
          <p class="mt-1 text-sm text-slate-600">发送范围：当前结构化简历、未识别内容，以及按本次请求选择的直接身份信息。</p>
        </div>
        <el-button type="primary" :disabled="!canStart" @click="begin">全文诊断</el-button>
      </div>
      <p v-if="records.length" class="mt-4 text-sm text-slate-500">已有 {{ records.length }} 条独立诊断记录；诊断不自动覆盖当前简历。</p>
    </section>

    <section v-if="task?.record?.diagnosis" aria-label="诊断结果" class="space-y-6">
      <article class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <h2 class="text-lg font-semibold text-slate-900">诊断结果</h2>
          <el-button size="small" @click="recover">恢复最近诊断任务</el-button>
        </div>
        <p v-if="overallIsValid && expectedOverall !== null" class="mt-4 text-2xl font-semibold text-teal-800">综合分：{{ expectedOverall }}</p>
        <p v-else class="mt-4 text-lg font-semibold text-slate-800">{{ overallIsValid ? '综合分：信息不足，不计算' : '综合分：诊断结果不符合既定规则，不显示' }}</p>
        <p class="mt-1 text-sm text-slate-500">综合分是三个维度分数的算术平均值；任一维度信息不足时不计算。</p>
        <div class="mt-5 grid gap-4 md:grid-cols-3">
          <article v-for="dimension in task.record.diagnosis.dimensions" :key="dimension.key" class="rounded-xl border border-slate-200 bg-slate-50 p-4">
            <h3 class="font-semibold text-slate-900">{{ dimension.name }}</h3>
            <p v-if="dimension.status === 'insufficient' || dimension.score === null" class="mt-2 font-medium text-amber-800">信息不足</p>
            <p v-else class="mt-2 text-2xl font-semibold text-teal-800">{{ dimension.score }}</p>
            <h4 class="mt-3 text-xs font-semibold uppercase tracking-wide text-slate-500">证据</h4>
            <ul class="mt-1 list-disc space-y-1 pl-4 text-sm leading-6 text-slate-700">
              <li v-for="(item, index) in dimension.evidence" :key="index">{{ item }}</li>
            </ul>
            <h4 class="mt-3 text-xs font-semibold uppercase tracking-wide text-slate-500">判断依据</h4>
            <p class="mt-1 text-sm leading-6 text-slate-600">{{ dimension.basis }}</p>
          </article>
        </div>
      </article>

      <article class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 class="text-lg font-semibold text-slate-900">问题与建议</h2>
        <p class="mt-1 text-sm text-slate-500">按高、中、低优先级排序；每条标明位置、判定理由和基础优化建议。</p>
        <ol class="mt-4 space-y-4">
          <li v-for="issue in sortedIssues" :key="`${issue.location}-${issue.problem}`" class="rounded-xl border border-slate-200 p-4">
            <div class="flex flex-wrap items-center gap-2">
              <span class="rounded-full bg-slate-900 px-3 py-1 text-xs font-semibold text-white">{{ priorityLabels[issue.priority] }}优先级</span>
              <span class="text-sm font-medium text-slate-700">{{ issue.location }}</span>
            </div>
            <p class="mt-2 font-medium text-slate-900">{{ issue.problem }}</p>
            <p class="mt-2 text-sm leading-6 text-slate-600"><strong>判定理由：</strong>{{ issue.reason }}</p>
            <p class="mt-2 text-sm leading-6 text-slate-600"><strong>建议：</strong>{{ issue.suggestion }}</p>
          </li>
        </ol>
        <p class="mt-4 text-sm text-slate-500">{{ task.record.diagnosis.disclaimer }}</p>
      </article>
    </section>

    <el-dialog v-model="open" title="确认全文诊断" width="min(760px, 92vw)" :close-on-click-modal="false">
      <template v-if="!task?.record && retryPreview">
        <p class="text-sm font-medium text-slate-700">重试将创建新的诊断任务，原任务状态保留不变。</p>
        <p class="mt-3 text-sm text-slate-600">重试使用的输入（来自原任务快照）：</p>
        <pre class="mt-2 max-h-64 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap">{{ retrySnapshotText(task?.input_snapshot) }}</pre>
        <p class="mt-3 text-sm text-slate-600">重试使用的模型配置（当前选定）：</p>
        <p class="mt-1 text-sm text-slate-700">{{ selectedConfig?.base_url || '未选择模型配置' }}（模型：{{ selectedConfig?.model_name || '未知' }}，配置版本 {{ selectedConfig?.config_revision ?? '未知' }}）</p>
        <p class="mt-3 text-sm text-slate-600">重试不会使用当前简历内容重新生成；如需按当前简历重新运行，请关闭后使用“全文诊断”。</p>
      </template>
      <template v-else-if="!task?.record">
        <p class="leading-6 text-slate-700">本次将发送当前结构化简历和未识别内容，接收服务：{{ selectedConfig?.base_url }}</p>
        <p class="mt-2 text-sm leading-6 text-slate-600">模型服务政策和潜在费用由配置服务方决定。发送内容只用于当前简历诊断，不会写回当前简历。</p>
        <p class="mt-4 text-sm font-medium text-slate-700">实际发送文本预览：</p>
        <pre class="mt-2 max-h-64 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap">{{ refreshSnapshotPreview() }}</pre>
        <el-checkbox v-model="allowIdentityInfo" class="mt-4">本次明确允许发送姓名、电话、邮箱或住址等直接身份信息</el-checkbox>
        <p v-if="task?.status" class="mt-3 text-sm text-slate-600">任务状态：{{ task.status }}</p>
        <p v-if="task?.error_category" role="alert" class="mt-3 text-sm text-rose-700">{{ task.error_category }}</p>
      </template>
      <template v-else>
        <p class="text-sm text-slate-600">诊断记录已保存，独立于当前简历保存；当前简历不会被自动覆盖。</p>
        <p class="mt-3 text-sm text-slate-700">三维证据、问题位置、优先级理由和建议已显示在页面下方。</p>
      </template>
      <template #footer>
        <template v-if="retryPreview && !task?.record">
          <el-button @click="cancelRetryPreview">返回</el-button>
          <el-button type="primary" @click="confirmRetry">确认重试</el-button>
        </template>
        <template v-else-if="!task?.record && task">
          <el-button v-if="task.status === 'failed'" type="primary" @click="openRetryPreview">重试</el-button>
          <el-button @click="cancelTask">取消任务</el-button>
        </template>
        <template v-else>
          <el-button @click="cancel">关闭</el-button>
        </template>
        <el-button v-if="!task?.record && !task && !retryPreview" type="primary" @click="confirm">确认并发送</el-button>
      </template>
    </el-dialog>
  </main>
</template>