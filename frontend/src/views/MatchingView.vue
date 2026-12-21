<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useResumeStore } from '../stores/resume'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { useJobTargetsStore } from '../stores/jobTargets'
import {
  cancelMatchingTask,
  createMatchingTask,
  getMatchingTask,
  listMatchingRecords,
  matchingEventsUrl,
  previewMatching,
  retryMatchingTask,
  startMatchingTask,
} from '../domain/matching-api'
import type { MatchingRecord, MatchingTask } from '../domain/matching-api'
import { confirmResumeOutbound, listModelConfigs } from '../domain/model-config-api'
import type { ModelConfig } from '../domain/model-config-api'
import { retrySnapshotText } from '../domain/retry-snapshot'

const store = useResumeStore()
const versionsStore = useResumeVersionsStore()
const targetsStore = useJobTargetsStore()
const configs = ref<ModelConfig[]>([])
const records = ref<MatchingRecord[]>([])
const open = ref(false)
const allowIdentityInfo = ref(false)
const task = ref<MatchingTask | null>(null)
const status = ref('')
const error = ref('')
const finalPreview = ref('')
const taskStatus = ref('')
const retryPreview = ref(false)
const targetFilter = ref<number | ''>('')
const selectedConfig = computed(() => configs.value.find((config) => config.is_selected))
const selectedTarget = computed(() => targetsStore.selectedTarget)
const canStart = computed(
  () =>
    Boolean(store.resume && !store.isStale && store.saveStatus === 'saved' && store.resume.parseStatus === 'parsed' && selectedConfig.value && selectedTarget.value),
)
const startHint = computed(() => {
  if (!store.resume || store.isStale || store.saveStatus !== 'saved' || store.resume.parseStatus !== 'parsed')
    return '请先保存并解析当前结构化简历；过期、未保存或解析失败内容不能发起匹配分析。'
  if (!selectedConfig.value) return '请先选择模型配置。'
  if (!selectedTarget.value) return '请先在「岗位目标」中选择一个已保存岗位目标。'
  return ''
})
const overallIsValid = computed(() => {
  const matching = task.value?.record?.matching
  if (!matching) return true
  const dimensions = matching.dimensions ?? []
  if (dimensions.length !== 3 || dimensions.some((d) => d.status === 'insufficient' || d.score === null))
    return matching.overall_score === null
  const expected = dimensions.reduce((sum, d) => sum + (d.score ?? 0), 0) / 3
  return matching.overall_score !== null && Math.abs(matching.overall_score - expected) <= 0.5
})
const expectedOverall = computed(() => {
  const dimensions = task.value?.record?.matching.dimensions ?? []
  if (dimensions.length !== 3 || dimensions.some((d) => d.status === 'insufficient' || d.score === null)) return null
  return Math.round(dimensions.reduce((sum, d) => sum + (d.score ?? 0), 0) / 3)
})
const filteredRecords = computed(() =>
  targetFilter.value === '' ? records.value : records.value.filter((record) => record.job_target_id === targetFilter.value),
)
let source: EventSource | null = null

function filterIdentityInfo(text: string): string {
  if (allowIdentityInfo.value) return text
  return text
    .replace(/\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b/gi, '[已过滤身份信息]')
    .replace(/(?<!\d)(?:\+?\d[\d ()-]{7,}\d)(?!\d)/g, '[已过滤身份信息]')
    .replace(/^\s*(?:姓名|联系电话|手机|电话|邮箱|电子邮件|住址|家庭住址|地址)\s*[：:]\s*.*$/gim, '[已过滤身份信息]')
}

function renderLocalPreview(): string {
  if (!store.resume) return ''
  const sections = store.resume.sections.map((section) => `## ${section.title}\n${section.entries.map(filterIdentityInfo).join('\n\n')}`).join('\n\n')
  const fragments = store.resume.unrecognizedSegments.map((fragment) => `## 未识别内容\n${filterIdentityInfo(fragment)}`)
  const target = selectedTarget.value
  const targetBlock = target ? `## 岗位目标\n${target.position_name}\n\n${target.jd}${target.company ? `\n\n${target.company}` : ''}` : ''
  return [sections, ...fragments, targetBlock].filter(Boolean).join('\n\n')
}

async function load() {
  error.value = ''
  await store.load()
  configs.value = await listModelConfigs().catch(() => [])
  if (versionsStore.selectedId !== null) {
    await targetsStore.load(versionsStore.selectedId).catch(() => undefined)
  }
  records.value = await listMatchingRecords().catch(() => [])
}

onMounted(load)
onBeforeUnmount(() => source?.close())

// 版本 store 可能在本视图挂载后才完成加载：selectedId 就绪后再拉岗位目标与记录
watch(
  () => versionsStore.selectedId,
  async (versionId) => {
    if (versionId === null) return
    await targetsStore.load(versionId).catch(() => undefined)
    records.value = await listMatchingRecords().catch(() => records.value)
  },
)

async function begin() {
  if (!canStart.value) {
    error.value = startHint.value || '无法发起匹配分析。'
    return
  }
  allowIdentityInfo.value = false
  task.value = null
  error.value = ''
  status.value = ''
  retryPreview.value = false
  open.value = true
  finalPreview.value = renderLocalPreview()
}

function cancel() {
  source?.close()
  open.value = false
  task.value = null
  retryPreview.value = false
}

function beginWatchMatchingTask(created: MatchingTask) {
  task.value = created
  taskStatus.value = 'running'
  source?.close()
  source = new EventSource(matchingEventsUrl(created.task_id))
  source.addEventListener('status', (event) => {
    const update = JSON.parse((event as MessageEvent).data) as MatchingTask
    taskStatus.value = update.status
    task.value = { ...task.value!, ...update }
    if (update.record) {
      status.value = '匹配记录已保存'
      void refreshRecords()
    }
    if (update.error_category) error.value = update.error_category
    if (['succeeded', 'failed', 'cancelled', 'timeout'].includes(update.status)) source?.close()
  })
  source.onerror = () => {
    taskStatus.value = 'disconnected'
    task.value = { ...task.value!, status: 'disconnected', error_category: '连接中断，可重新连接同一匹配任务。' }
    error.value = '连接中断；任务已保留，可重新连接同一任务，不会自动重新提交请求。'
    source?.close()
  }
}

async function confirm() {
  const config = selectedConfig.value
  const resume = store.resume
  const target = selectedTarget.value
  if (!config || !resume || !target) return
  status.value = '正在创建匹配任务…'
  try {
    const request = {
      resume_id: versionsStore.selectedId ?? undefined,
      raw_revision: resume.rawRevision ?? 1,
      structure_revision: resume.structureRevision ?? 1,
      config_id: config.id,
      job_target_id: target.id,
      allow_identity_info: allowIdentityInfo.value,
    }
    const preview = await previewMatching(request)
    finalPreview.value = JSON.stringify(preview.input_snapshot, null, 2)
    await confirmResumeOutbound(config.id)
    const created = await createMatchingTask(request)
    status.value = '正在分析岗位匹配…'
    retryPreview.value = false
    await startMatchingTask(created.task_id)
    beginWatchMatchingTask(created)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法创建匹配任务。'
  }
}

async function openRetryPreview() {
  configs.value = await listModelConfigs().catch(() => configs.value)
  retryPreview.value = true
}

function cancelRetryPreview() {
  retryPreview.value = false
}

async function confirmRetry() {
  const failedTask = task.value
  if (!failedTask) return
  status.value = '正在创建重试匹配任务…'
  try {
    const retried = await retryMatchingTask(failedTask.task_id)
    retryPreview.value = false
    await startMatchingTask(retried.task_id)
    status.value = '正在分析岗位匹配…'
    beginWatchMatchingTask(retried)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法重试匹配任务。'
    retryPreview.value = false
  }
}

async function recover() {
  const latest = records.value[0]
  if (!latest?.task_id) return
  try {
    task.value = await getMatchingTask(latest.task_id)
    open.value = true
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法恢复匹配任务。'
  }
}

async function cancelTask() {
  if (!task.value) return
  try {
    const cancelled = await cancelMatchingTask(task.value.task_id)
    task.value = { ...task.value, ...cancelled, error_category: cancelled.error_category ?? '用户已取消' }
    source?.close()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '取消任务失败。'
  }
}

async function refreshRecords() {
  records.value = await listMatchingRecords().catch(() => records.value)
}

function staleLabel(record: MatchingRecord): string {
  const parts: string[] = []
  if (record.input_stale) parts.push('基于旧内容')
  if (record.target_stale) parts.push('基于旧目标')
  return parts.join(' · ')
}
</script>

<template>
  <main class="mx-auto min-h-screen max-w-6xl px-5 py-12 sm:px-8">
    <header class="mb-8 border-b border-slate-200 pb-6">
      <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
      <h1 class="text-3xl font-semibold tracking-tight text-slate-900">岗位匹配</h1>
      <p class="mt-2 max-w-3xl text-slate-600">
        使用你配置的模型服务，比较当前结构化简历与所选岗位目标（JD）。匹配是辅助判断，不预测招聘或录用结果；匹配分析可选，不使用其他功能前无需先匹配。
      </p>
      <p class="mt-4 text-sm text-slate-500">
        评分维度：关键词匹配、经历匹配、技能匹配，各 0–100 分，综合分为算术平均；任一维信息不足时不计算综合分，缺少岗位要求列为未匹配。
      </p>
    </header>

    <p v-if="status" role="status" class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{{ status }}</p>
    <p v-if="error" role="alert" class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{{ error }}</p>

    <section v-if="!store.loading" class="mb-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div class="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 class="text-lg font-semibold text-slate-900">发起岗位匹配</h2>
          <p class="mt-1 text-sm text-slate-600">接收服务：{{ selectedConfig?.base_url || '尚未选择模型配置' }}</p>
          <p class="mt-1 text-sm text-slate-600">发送范围：当前结构化简历、未识别内容、所选岗位目标（JD），以及按本次请求选择的直接身份信息。</p>
          <p class="mt-1 text-sm text-slate-600">
            已选岗位目标：{{ selectedTarget ? `${selectedTarget.position_name}${selectedTarget.company ? `（${selectedTarget.company}）` : ''}` : '尚未选择' }}
          </p>
        </div>
        <el-button type="primary" data-testid="start-matching-button" :disabled="!canStart" @click="begin">发起匹配分析</el-button>
      </div>
      <p v-if="startHint" class="mt-3 text-sm text-slate-500">{{ startHint }}</p>
      <p v-if="records.length" class="mt-4 text-sm text-slate-500">已有 {{ records.length }} 条独立匹配记录；匹配记录不会覆盖当前简历或其他岗位的结果。</p>
    </section>

    <section v-if="task?.record?.matching" aria-label="匹配结果" class="space-y-6">
      <article class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <h2 class="text-lg font-semibold text-slate-900">匹配结果</h2>
          <el-button size="small" @click="recover">恢复最近匹配任务</el-button>
        </div>
        <p v-if="overallIsValid && expectedOverall !== null" class="mt-4 text-2xl font-semibold text-teal-800">综合分：{{ expectedOverall }}</p>
        <p v-else class="mt-4 text-lg font-semibold text-slate-800">{{ overallIsValid ? '综合分：信息不足，不计算' : '综合分：匹配结果不符合既定规则，不显示' }}</p>
        <p class="mt-1 text-sm text-slate-500">综合分是三个维度分数的算术平均值；任一维度信息不足时不计算。</p>
        <div class="mt-5 grid gap-4 md:grid-cols-3">
          <article v-for="dimension in task.record.matching.dimensions" :key="dimension.key" class="rounded-xl border border-slate-200 bg-slate-50 p-4">
            <h3 class="font-semibold text-slate-900">{{ dimension.name }}</h3>
            <p v-if="dimension.status === 'insufficient' || dimension.score === null" class="mt-2 font-medium text-amber-800">信息不足</p>
            <p v-else class="mt-2 text-2xl font-semibold text-teal-800">{{ dimension.score }}</p>
            <h4 class="mt-3 text-xs font-semibold uppercase tracking-wide text-slate-500">JD 证据</h4>
            <ul class="mt-1 list-disc space-y-1 pl-4 text-sm leading-6 text-slate-700">
              <li v-for="(item, index) in dimension.jd_evidence" :key="`jd-${index}`">{{ item }}</li>
              <li v-if="!dimension.jd_evidence.length" class="text-slate-400">无</li>
            </ul>
            <h4 class="mt-3 text-xs font-semibold uppercase tracking-wide text-slate-500">简历证据</h4>
            <ul class="mt-1 list-disc space-y-1 pl-4 text-sm leading-6 text-slate-700">
              <li v-for="(item, index) in dimension.resume_evidence" :key="`resume-${index}`">{{ item }}</li>
              <li v-if="!dimension.resume_evidence.length" class="text-slate-400">无</li>
            </ul>
            <h4 class="mt-3 text-xs font-semibold uppercase tracking-wide text-slate-500">判断依据</h4>
            <p class="mt-1 text-sm leading-6 text-slate-600">{{ dimension.basis }}</p>
          </article>
        </div>
      </article>

      <article class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 class="text-lg font-semibold text-slate-900">关键词与硬技能</h2>
        <div class="mt-4 grid gap-4 md:grid-cols-2">
          <div>
            <h3 class="text-sm font-semibold text-slate-700">已匹配关键词</h3>
            <ul class="mt-1 list-disc space-y-1 pl-4 text-sm text-slate-700">
              <li v-for="item in task.record.matching.matched_keywords" :key="item.term">{{ item.term }} — 简历证据：{{ item.resume_evidence }}</li>
              <li v-if="!task.record.matching.matched_keywords.length" class="text-slate-400">无</li>
            </ul>
            <h3 class="mt-4 text-sm font-semibold text-slate-700">缺失关键词</h3>
            <ul class="mt-1 list-disc space-y-1 pl-4 text-sm text-slate-700">
              <li v-for="item in task.record.matching.missing_keywords" :key="item">{{ item }}</li>
              <li v-if="!task.record.matching.missing_keywords.length" class="text-slate-400">无</li>
            </ul>
          </div>
          <div>
            <h3 class="text-sm font-semibold text-slate-700">已匹配硬技能</h3>
            <ul class="mt-1 list-disc space-y-1 pl-4 text-sm text-slate-700">
              <li v-for="item in task.record.matching.matched_skills" :key="item.term">{{ item.term }} — 简历证据：{{ item.resume_evidence }}</li>
              <li v-if="!task.record.matching.matched_skills.length" class="text-slate-400">无</li>
            </ul>
            <h3 class="mt-4 text-sm font-semibold text-slate-700">缺失硬技能</h3>
            <ul class="mt-1 list-disc space-y-1 pl-4 text-sm text-slate-700">
              <li v-for="item in task.record.matching.missing_skills" :key="item">{{ item }}</li>
              <li v-if="!task.record.matching.missing_skills.length" class="text-slate-400">无</li>
            </ul>
          </div>
        </div>
        <h3 class="mt-4 text-sm font-semibold text-slate-700">未匹配的岗位要求</h3>
        <ul class="mt-1 list-disc space-y-1 pl-4 text-sm text-slate-700">
          <li v-for="item in task.record.matching.missing_requirements" :key="item">{{ item }}</li>
          <li v-if="!task.record.matching.missing_requirements.length" class="text-slate-400">无</li>
        </ul>
        <p class="mt-4 text-sm text-slate-500">{{ task.record.matching.disclaimer || '匹配分析是辅助判断，不预测招聘或录用结果。' }}</p>
      </article>
    </section>

    <section class="mt-10 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="text-lg font-semibold text-slate-900">匹配记录</h2>
        <div class="flex items-center gap-2">
          <label class="text-sm text-slate-600" for="matching-target-filter">按岗位目标筛选</label>
          <select
            id="matching-target-filter"
            v-model="targetFilter"
            class="rounded-lg border border-slate-300 px-2 py-1 text-sm"
            aria-label="按岗位目标筛选匹配记录"
            data-testid="matching-target-filter"
            @change="refreshRecords"
          >
            <option value="">全部岗位目标</option>
            <option v-for="target in targetsStore.targets" :key="target.id" :value="target.id">{{ target.position_name }}</option>
          </select>
        </div>
      </div>
      <p v-if="!filteredRecords.length" class="mt-4 text-sm text-slate-500">尚无匹配记录。</p>
      <ul v-else class="mt-4 space-y-3" aria-label="匹配记录列表">
        <li v-for="record in filteredRecords" :key="record.id" class="rounded-xl border border-slate-200 p-4" data-testid="matching-record-item">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p class="text-xs font-medium text-slate-500">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span>
              </p>
              <h3 class="mt-1 font-semibold text-slate-900">{{ record.target_snapshot.position_name }}</h3>
              <p class="mt-1 text-sm text-slate-600">
                综合分：{{ record.matching.overall_score === null ? '信息不足，不计算' : Math.round(record.matching.overall_score) }}
                · 原始文本版本 {{ record.raw_revision }}
              </p>
            </div>
            <span
              v-if="staleLabel(record)"
              class="rounded-full bg-amber-100 px-2 py-1 text-xs font-medium text-amber-800"
              data-testid="matching-record-stale"
            >{{ staleLabel(record) }}</span>
          </div>
        </li>
      </ul>
    </section>

    <el-dialog v-model="open" title="确认岗位匹配分析" width="min(760px, 92vw)" :close-on-click-modal="false">
      <template v-if="!task?.record && retryPreview">
        <p class="text-sm font-medium text-slate-700">重试将创建新的匹配任务，原任务状态保留不变。</p>
        <p class="mt-3 text-sm text-slate-600">重试使用的输入（来自原任务快照）：</p>
        <pre class="mt-2 max-h-64 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap">{{ retrySnapshotText(task?.input_snapshot) }}</pre>
        <p class="mt-3 text-sm text-slate-600">重试使用的模型配置（当前选定）：</p>
        <p class="mt-1 text-sm text-slate-700">{{ selectedConfig?.base_url || '未选择模型配置' }}（模型：{{ selectedConfig?.model_name || '未知' }}，配置版本 {{ selectedConfig?.config_revision ?? '未知' }}）</p>
        <p class="mt-3 text-sm text-slate-600">重试继续绑定原简历版本与岗位目标，不会使用当前简历内容重新生成；如需按当前简历重新运行，请关闭后重新发起匹配分析。</p>
      </template>
      <template v-else-if="!task?.record">
        <p class="leading-6 text-slate-700">
          本次将发送当前结构化简历、未识别内容与所选岗位目标（{{ selectedTarget?.position_name }}），接收服务：{{ selectedConfig?.base_url }}
        </p>
        <p class="mt-2 text-sm leading-6 text-slate-600">模型服务政策和潜在费用由配置服务方决定。发送内容只用于当前岗位匹配分析，不会写回当前简历。</p>
        <p class="mt-4 text-sm font-medium text-slate-700">实际发送文本预览：</p>
        <pre class="mt-2 max-h-64 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap">{{ finalPreview }}</pre>
        <el-checkbox v-model="allowIdentityInfo" class="mt-4">本次明确允许发送姓名、电话、邮箱或住址等直接身份信息</el-checkbox>
        <p v-if="task?.status" class="mt-3 text-sm text-slate-600">任务状态：{{ task.status }}</p>
        <p v-if="task?.error_category" role="alert" class="mt-3 text-sm text-rose-700">{{ task.error_category }}</p>
      </template>
      <template v-else>
        <p class="text-sm text-slate-600">匹配记录已保存，独立于当前简历与其他岗位结果；当前简历不会被自动覆盖。</p>
        <p class="mt-3 text-sm text-slate-700">三维评分、JD 与简历证据、关键词与硬技能清单已显示在页面下方。</p>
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
        <el-button v-if="!task?.record && !task && !retryPreview" type="primary" data-testid="confirm-matching-send" @click="confirm">确认并发送</el-button>
      </template>
    </el-dialog>
  </main>
</template>
