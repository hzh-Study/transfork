<template>
  <div class="stack" data-od-id="page-diagnosis">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / FULL DIAGNOSIS</div>
      <h1>全文诊断</h1>
      <p class="page-lead">
        诊断当前结构化简历和未识别内容。评分、优先级和建议基于发送内容，是辅助判断，不是招聘结果预测。
      </p>
    </header>

    <div v-if="status" role="status" class="status-bar status-ok">{{ status }}</div>
    <div v-if="error" role="alert" class="status-bar status-err">{{ error }}</div>

    <section v-if="!store.loading" class="panel" data-od-id="panel-diagnosis-start">
      <div class="panel-head">
        <h2>发起全文诊断</h2>
        <el-button type="primary" :disabled="!canStart" @click="begin">全文诊断</el-button>
      </div>
      <div class="panel-body stack-sm">
        <dl class="kv">
          <dt>接收服务</dt>
          <dd class="mono">{{ selectedConfig?.base_url || '尚未选择模型配置' }}</dd>
          <dt>发送范围</dt>
          <dd>当前结构化简历、未识别内容，以及按本次请求选择的直接身份信息。</dd>
        </dl>
        <p class="page-note" style="margin-top: 0">
          评分依据：结构完整性、内容量化程度、语言专业性；实际缺少内容按可观察标准评估，只有无法判断时标为“信息不足”，任一维度信息不足时不计算综合分。
        </p>
        <p v-if="records.length" class="xs muted">
          已有 {{ records.length }} 条独立诊断记录；诊断不自动覆盖当前简历。
        </p>
      </div>
    </section>

    <!-- 低内容页承接：最近诊断记录摘要（详情在结果记录页查看） -->
    <section v-if="records.length && !task?.record" class="panel" data-od-id="panel-diagnosis-recent">
      <div class="panel-head">
        <h2>最近诊断记录</h2>
        <el-button size="small" @click="router.push('/results')">查看全部（{{ records.length }} 条）</el-button>
      </div>
      <div class="panel-body">
        <article v-for="record in recentRecords" :key="record.id" class="list-row">
          <div class="grow">
            <div class="list-title">
              <span>综合分：{{ formatScore(record.diagnosis.overall_score) }}</span>
              <span class="xs muted">原始文本版本 {{ record.raw_revision }}</span>
            </div>
            <div class="small dim mt-1">
              问题 {{ record.diagnosis.issues.length }} 条
              （高 {{ issueCount(record, 'high') }} · 中 {{ issueCount(record, 'medium') }} · 低 {{ issueCount(record, 'low') }}）
            </div>
          </div>
          <div class="list-actions">
            <el-button size="small" @click="router.push('/results')">查看详情</el-button>
          </div>
        </article>
      </div>
    </section>

    <section v-if="task?.record?.diagnosis" aria-label="诊断结果" class="stack" data-od-id="panel-diagnosis-result">
      <div class="panel">
        <div class="panel-head">
          <h2>诊断结果</h2>
          <el-button size="small" @click="recover">恢复最近诊断任务</el-button>
        </div>
        <div class="panel-body stack">
          <div class="hero-score">
            <template v-if="overallIsValid && expectedOverall !== null">
              <span class="label">综合分：</span><span class="value">{{ expectedOverall }}</span>
            </template>
            <span v-else class="value text-val">综合分：{{ overallIsValid ? '信息不足，不计算' : '诊断结果不符合既定规则，不显示' }}</span>
          </div>
          <p class="xs muted">综合分是三个维度分数的算术平均值；任一维度信息不足时不计算。</p>
          <div class="grid-3">
            <article v-for="dimension in task.record.diagnosis.dimensions" :key="dimension.key" class="stat">
              <div class="stat-name"><span>{{ dimension.name }}</span></div>
              <p v-if="dimension.status === 'insufficient' || dimension.score === null" class="stat-value text-val">信息不足</p>
              <p v-else class="stat-value">{{ dimension.score }}<span class="unit">/100</span></p>
              <div class="field-label">证据</div>
              <ul class="stat-evidence">
                <li v-for="(item, index) in dimension.evidence" :key="index">{{ item }}</li>
              </ul>
              <div class="field-label">判断依据</div>
              <p class="xs muted">{{ dimension.basis }}</p>
            </article>
          </div>
        </div>
      </div>

      <div class="panel" data-od-id="panel-diagnosis-problems">
        <div class="panel-head"><h2>问题与建议</h2></div>
        <div class="panel-body stack-sm">
          <p class="small dim">按高、中、低优先级排序；每条标明位置、判定理由和基础优化建议。</p>
          <article
            v-for="issue in sortedIssues"
            :key="`${issue.location}-${issue.problem}`"
            class="list-row"
            data-od-id="diag-problem"
          >
            <div class="grow">
              <div class="list-title">
                <span class="prio" :class="prioClass[issue.priority]">{{ priorityLabels[issue.priority] }}优先级</span>
                <span>{{ issue.location }}</span>
              </div>
              <p class="small dim mt-2"><strong>{{ issue.problem }}</strong></p>
              <p class="xs muted">判定理由：{{ issue.reason }}</p>
              <p class="xs" style="color: var(--accent)">建议：{{ issue.suggestion }}</p>
            </div>
          </article>
          <p class="xs muted mt-4">{{ task.record.diagnosis.disclaimer }}</p>
        </div>
      </div>
    </section>

    <el-dialog v-model="open" title="确认全文诊断" width="min(760px, 92vw)" :close-on-click-modal="false">
      <template v-if="!task?.record && retryPreview">
        <p class="small dim">重试将创建新的诊断任务，原任务状态保留不变。</p>
        <p class="mt-3 small dim">重试使用的输入（来自原任务快照）：</p>
        <pre class="pre mt-2">{{ retrySnapshotText(task?.input_snapshot) }}</pre>
        <p class="mt-3 small dim">重试使用的模型配置（当前选定）：</p>
        <p class="mt-1 small dim">{{ selectedConfig?.base_url || '未选择模型配置' }}（模型：{{ selectedConfig?.model_name || '未知' }}，配置版本 {{ selectedConfig?.config_revision ?? '未知' }}）</p>
        <p class="mt-3 small dim">重试不会使用当前简历内容重新生成；如需按当前简历重新运行，请关闭后使用“全文诊断”。</p>
      </template>
      <template v-else-if="!task?.record">
        <p class="small dim">本次将发送当前结构化简历和未识别内容，接收服务：{{ selectedConfig?.base_url }}</p>
        <p class="mt-2 small muted">模型服务政策和潜在费用由配置服务方决定。发送内容只用于当前简历诊断，不会写回当前简历。</p>
        <p class="mt-4 field-label">实际发送文本预览：</p>
        <pre class="pre cn mt-2">{{ refreshSnapshotPreview() }}</pre>
        <el-checkbox v-model="allowIdentityInfo" class="mt-4">本次明确允许发送姓名、电话、邮箱或住址等直接身份信息</el-checkbox>
        <p v-if="task?.status" class="mt-3 small dim">任务状态：{{ task.status }}</p>
        <p v-if="task?.error_category" role="alert" class="mt-3 small" style="color: var(--danger)">{{ task.error_category }}</p>
      </template>
      <template v-else>
        <p class="small dim">诊断记录已保存，独立于当前简历保存；当前简历不会被自动覆盖。</p>
        <p class="mt-3 small dim">三维证据、问题位置、优先级理由和建议已显示在页面下方。</p>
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
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useResumeStore } from '../stores/resume'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { cancelDiagnosisTask, createDiagnosisTask, diagnosisEventsUrl, getCurrentResumeSnapshot, getDiagnosisTask, listDiagnosisRecords, previewDiagnosis, retryDiagnosisTask, startDiagnosisTask } from '../domain/diagnosis-api'
import type { DiagnosisRecord, DiagnosisTask } from '../domain/diagnosis-api'
import { confirmResumeOutbound, listModelConfigs } from '../domain/model-config-api'
import type { ModelConfig } from '../domain/model-config-api'
import { retrySnapshotText } from '../domain/retry-snapshot'

const store = useResumeStore()
const versionsStore = useResumeVersionsStore()
const router = useRouter()
const configs = ref<ModelConfig[]>([])
const records = ref<DiagnosisRecord[]>([])
/** 承接区只展示最近 3 条，完整列表在结果记录页 */
const recentRecords = computed(() => records.value.slice(0, 3))
function issueCount(record: DiagnosisRecord, priority: 'high' | 'medium' | 'low') {
  return record.diagnosis.issues.filter((issue) => issue.priority === priority).length
}
/** 综合分可能带浮点尾数（三维算术平均），展示取整；null 为信息不足 */
function formatScore(score: number | null) {
  return score === null ? '信息不足' : Math.round(score)
}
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
const prioClass = { high: 'prio-high', medium: 'prio-medium', low: 'prio-low' } as const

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
      resume_id: versionsStore.selectedId ?? undefined,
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

async function openRetryPreview() {
  // 服务端重试读取最新 is_selected；打开预览前重新拉取，保证展示与实际使用一致
  configs.value = await listModelConfigs().catch(() => configs.value)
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
