<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useResumeStore } from '../stores/resume'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { useJobTargetsStore } from '../stores/jobTargets'
import {
  cancelTargetedOptimizationTask,
  createTargetedOptimizationTask,
  getTargetedOptimizationTask,
  listTargetedOptimizationRecords,
  previewTargetedOptimization,
  retryTargetedOptimizationTask,
  startTargetedOptimizationTask,
  targetedOptimizationEventsUrl,
} from '../domain/targeted-optimization-api'
import type { TargetedOptimizationInput, TargetedOptimizationPreview, TargetedRecord, TargetedTask } from '../domain/targeted-optimization-api'
import { confirmResumeOutbound, listModelConfigs } from '../domain/model-config-api'
import type { ModelConfig } from '../domain/model-config-api'
import { retrySnapshotText } from '../domain/retry-snapshot'
import {
  DEFAULT_OPTIMIZATION_STRENGTH,
  JOB_CATEGORIES,
  OPTIMIZATION_STRENGTHS,
  ROLE_RULE_SCOPE_NOTE,
  STRENGTH_DESCRIPTIONS,
} from '../domain/role-rules'
import { useSuggestionsStore } from '../stores/suggestions'
import SuggestionReviewDialog from '../components/SuggestionReviewDialog.vue'

const store = useResumeStore()
const versionsStore = useResumeVersionsStore()
const targetsStore = useJobTargetsStore()
const suggestionsStore = useSuggestionsStore()
const configs = ref<ModelConfig[]>([])
const records = ref<TargetedRecord[]>([])
const open = ref(false)
const allowIdentityInfo = ref(false)
const task = ref<TargetedTask | null>(null)
const status = ref('')
const error = ref('')
const finalPreview = ref('')
const previewLoading = ref(false)
const retryPreview = ref(false)
const targetFilter = ref<number | ''>('')
const optimizationCategory = ref<string>('通用')
const optimizationStrength = ref<string>(DEFAULT_OPTIMIZATION_STRENGTH)
const showSuggestionReview = ref(false)
const selectedConfig = computed(() => configs.value.find((config) => config.is_selected))
const selectedTarget = computed(() => targetsStore.selectedTarget)
const versionDefaultCategory = computed(() => versionsStore.selected?.job_category ?? '通用')
const strengthHint = (value: string) => STRENGTH_DESCRIPTIONS[value] ?? ''
const canStart = computed(
  () =>
    Boolean(store.resume && !store.isStale && store.saveStatus === 'saved' && store.resume.parseStatus === 'parsed' && selectedConfig.value && selectedTarget.value),
)
const startHint = computed(() => {
  if (!store.resume || store.isStale || store.saveStatus !== 'saved' || store.resume.parseStatus !== 'parsed')
    return '请先保存并解析当前结构化简历；过期、未保存或解析失败内容不能发起定向优化。'
  if (!selectedConfig.value) return '请先选择模型配置。'
  if (!selectedTarget.value) return '请先在「岗位目标」中选择一个已保存岗位目标。'
  return ''
})
const filteredRecords = computed(() =>
  targetFilter.value === '' ? records.value : records.value.filter((record) => record.job_target_id === targetFilter.value),
)
let source: EventSource | null = null

function requestPayload(): TargetedOptimizationInput | null {
  const config = selectedConfig.value
  const resume = store.resume
  const target = selectedTarget.value
  if (!config || !resume || !target) return null
  return {
    resume_id: versionsStore.selectedId ?? undefined,
    raw_revision: resume.rawRevision ?? 1,
    structure_revision: resume.structureRevision ?? 1,
    config_id: config.id,
    job_target_id: target.id,
    allow_identity_info: allowIdentityInfo.value,
    job_category: optimizationCategory.value,
    strength: optimizationStrength.value,
  }
}

async function refreshServerPreview() {
  const request = requestPayload()
  if (!request) return
  previewLoading.value = true
  try {
    const preview: TargetedOptimizationPreview = await previewTargetedOptimization(request)
    finalPreview.value = JSON.stringify(preview.input_snapshot, null, 2)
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
  if (versionsStore.selectedId !== null) {
    await targetsStore.load(versionsStore.selectedId).catch(() => undefined)
  }
  records.value = await listTargetedOptimizationRecords().catch(() => [])
}

onMounted(load)
onBeforeUnmount(() => source?.close())

// 版本 store 可能在本视图挂载后才完成加载：selectedId 就绪后再拉岗位目标与记录
watch(
  () => versionsStore.selectedId,
  async (versionId) => {
    if (versionId === null) return
    await targetsStore.load(versionId).catch(() => undefined)
    records.value = await listTargetedOptimizationRecords().catch(() => records.value)
  },
)

// 身份信息按次放行变化 → 重新获取服务端最终外发预览
watch(allowIdentityInfo, () => {
  if (open.value && !task.value && !retryPreview.value) void refreshServerPreview()
})

async function begin() {
  if (!canStart.value) {
    error.value = startHint.value || '无法发起定向优化。'
    return
  }
  allowIdentityInfo.value = false
  optimizationCategory.value = versionDefaultCategory.value
  optimizationStrength.value = DEFAULT_OPTIMIZATION_STRENGTH
  task.value = null
  error.value = ''
  status.value = ''
  retryPreview.value = false
  open.value = true
  finalPreview.value = ''
  await refreshServerPreview()
}

function cancel() {
  source?.close()
  open.value = false
  // 成功产生记录后关闭对话框要保留页面结果区（对话框文案「已显示在页面上方」
  // 即指向该区，且「确认 AI 建议」入口在其中）；仅未产生记录时才清空任务
  if (!task.value?.record) task.value = null
  retryPreview.value = false
}

function beginWatchTargetedTask(created: TargetedTask) {
  task.value = created
  source?.close()
  source = new EventSource(targetedOptimizationEventsUrl(created.task_id))
  source.addEventListener('status', (event) => {
    const update = JSON.parse((event as MessageEvent).data) as TargetedTask
    task.value = { ...task.value!, ...update }
    if (update.record) {
      status.value = '岗位定向优化记录已保存'
      void refreshRecords()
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

async function confirm() {
  const request = requestPayload()
  const config = selectedConfig.value
  if (!request || !config) return
  status.value = '正在创建定向优化任务…'
  try {
    await refreshServerPreview()
    await confirmResumeOutbound(config.id)
    const created = await createTargetedOptimizationTask(request)
    status.value = '正在生成岗位定向优化建议…'
    retryPreview.value = false
    await startTargetedOptimizationTask(created.task_id)
    beginWatchTargetedTask(created)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法创建定向优化任务。'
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
  status.value = '正在创建重试定向优化任务…'
  try {
    const retried = await retryTargetedOptimizationTask(failedTask.task_id)
    retryPreview.value = false
    await startTargetedOptimizationTask(retried.task_id)
    status.value = '正在生成岗位定向优化建议…'
    beginWatchTargetedTask(retried)
  } catch (cause) {
    status.value = ''
    error.value = cause instanceof Error ? cause.message : '无法重试定向优化任务。'
    retryPreview.value = false
  }
}

async function recover() {
  const latest = records.value[0]
  if (!latest?.task_id) return
  try {
    task.value = await getTargetedOptimizationTask(latest.task_id)
    open.value = true
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '无法恢复定向优化任务。'
  }
}

async function cancelTask() {
  if (!task.value) return
  try {
    const cancelled = await cancelTargetedOptimizationTask(task.value.task_id)
    task.value = { ...task.value, ...cancelled, error_category: cancelled.error_category ?? '用户已取消' }
    source?.close()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '取消任务失败。'
  }
}

async function refreshRecords() {
  records.value = await listTargetedOptimizationRecords().catch(() => records.value)
  await suggestionsStore.load().catch(() => undefined)
}

function staleLabel(record: TargetedRecord): string {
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
      <h1 class="text-3xl font-semibold tracking-tight text-slate-900">岗位定向优化</h1>
      <p class="mt-2 max-w-3xl text-slate-600">
        针对已保存岗位目标（JD）生成定向优化建议：发送当前结构化简历、未识别内容与所选 JD，优先按 JD 调整经历展示与内容重点。无需先做匹配；建议必须逐条确认后才写入当前简历版本。
      </p>
      <p class="mt-4 text-sm text-slate-500">
        缺失关键词与技能只作为待核实建议出现，不会直接写入简历；不同岗位目标的记录相互独立，可按目标筛选。
      </p>
    </header>

    <p v-if="status" role="status" class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{{ status }}</p>
    <p v-if="error" role="alert" class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{{ error }}</p>

    <section v-if="!store.loading" class="mb-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div class="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 class="text-lg font-semibold text-slate-900">发起岗位定向优化</h2>
          <p class="mt-1 text-sm text-slate-600">接收服务：{{ selectedConfig?.base_url || '尚未选择模型配置' }}</p>
          <p class="mt-1 text-sm text-slate-600">发送范围：当前结构化简历、未识别内容、所选岗位目标（JD），以及按本次请求选择的直接身份信息。</p>
          <p class="mt-1 text-sm text-slate-600">
            已选岗位目标：{{ selectedTarget ? `${selectedTarget.position_name}${selectedTarget.company ? `（${selectedTarget.company}）` : ''}` : '尚未选择' }}
          </p>
          <p class="mt-1 text-sm text-slate-600">岗位类别：{{ optimizationCategory }} · 优化强度：{{ optimizationStrength }}（发起对话框中可单次覆盖）</p>
        </div>
        <el-button type="primary" data-testid="start-targeted-button" :disabled="!canStart" @click="begin">发起定向优化</el-button>
      </div>
      <p v-if="startHint" class="mt-3 text-sm text-slate-500">{{ startHint }}</p>
      <p class="mt-3 text-sm text-slate-500">匹配分析是可选辅助；直接发起定向优化不要求已有匹配记录。</p>
      <p v-if="records.length" class="mt-2 text-sm text-slate-500">已有 {{ records.length }} 条独立定向优化记录；不同岗位目标的结果互不覆盖。</p>
    </section>

    <section v-if="task?.record" aria-label="定向优化结果" class="mb-8 space-y-6">
      <article class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <h2 class="text-lg font-semibold text-slate-900">定向优化结果 · {{ task.record.target_snapshot.position_name }}</h2>
          <el-button size="small" @click="recover">恢复最近任务</el-button>
        </div>
        <p class="mt-2 text-sm text-slate-600">建议已进入逐条确认流程；只有接受或编辑后的内容才会写入当前简历版本并生成修改历史。</p>
        <h3 class="mt-4 text-sm font-semibold text-slate-700">缺失关键词（仅作建议，需核实后经确认流程写入）</h3>
        <ul class="mt-1 list-disc space-y-1 pl-4 text-sm text-slate-700">
          <li v-for="item in task.record.output.missing_keywords" :key="`kw-${item}`" data-testid="targeted-missing-keyword">{{ item }}</li>
          <li v-if="!task.record.output.missing_keywords.length" class="text-slate-400">无</li>
        </ul>
        <h3 class="mt-3 text-sm font-semibold text-slate-700">缺失硬技能（仅作建议）</h3>
        <ul class="mt-1 list-disc space-y-1 pl-4 text-sm text-slate-700">
          <li v-for="item in task.record.output.missing_skills" :key="`skill-${item}`">{{ item }}</li>
          <li v-if="!task.record.output.missing_skills.length" class="text-slate-400">无</li>
        </ul>
        <pre class="mt-4 max-h-80 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap" data-testid="targeted-output-text">{{ task.record.output.resume_text }}</pre>
        <div class="mt-4">
          <el-button type="primary" data-testid="open-suggestion-review" @click="showSuggestionReview = true">
            确认 AI 建议（{{ suggestionsStore.counts.pending }} 待处理）
          </el-button>
        </div>
      </article>
    </section>

    <section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="text-lg font-semibold text-slate-900">定向优化记录</h2>
        <div class="flex items-center gap-2">
          <label class="text-sm text-slate-600" for="targeted-target-filter">按岗位目标筛选</label>
          <select
            id="targeted-target-filter"
            v-model="targetFilter"
            class="rounded-lg border border-slate-300 px-2 py-1 text-sm"
            aria-label="按岗位目标筛选定向优化记录"
            data-testid="targeted-target-filter"
            @change="refreshRecords"
          >
            <option value="">全部岗位目标</option>
            <option v-for="target in targetsStore.targets" :key="target.id" :value="target.id">{{ target.position_name }}</option>
          </select>
        </div>
      </div>
      <p v-if="!filteredRecords.length" class="mt-4 text-sm text-slate-500">尚无定向优化记录。</p>
      <ul v-else class="mt-4 space-y-3" aria-label="定向优化记录列表">
        <li v-for="record in filteredRecords" :key="record.id" class="rounded-xl border border-slate-200 p-4" data-testid="targeted-record-item">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p class="text-xs font-medium text-slate-500">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span>
              </p>
              <h3 class="mt-1 font-semibold text-slate-900">{{ record.target_snapshot.position_name }}</h3>
              <p class="mt-1 text-sm text-slate-600">
                原文版本 {{ record.raw_revision }} · 缺失关键词 {{ record.output.missing_keywords.length }} 个
                · 待确认建议 {{ record.suggestions.filter((item) => item.state === 'pending').length }} 条
              </p>
            </div>
            <span
              v-if="staleLabel(record)"
              class="rounded-full bg-amber-100 px-2 py-1 text-xs font-medium text-amber-800"
              data-testid="targeted-record-stale"
            >{{ staleLabel(record) }}</span>
          </div>
        </li>
      </ul>
      <p class="mt-4 text-sm text-slate-500">定向优化记录与匹配记录相互独立；不提供跳过建议确认的「一键套用」。</p>
    </section>

    <el-dialog v-model="open" title="确认岗位定向优化" width="min(760px, 92vw)" :close-on-click-modal="false">
      <template v-if="!task?.record && retryPreview">
        <p class="text-sm font-medium text-slate-700">重试将创建新的定向优化任务，原任务状态保留不变。</p>
        <p class="mt-3 text-sm text-slate-600">重试使用的输入（来自原任务快照）：</p>
        <pre class="mt-2 max-h-64 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap">{{ retrySnapshotText(task?.input_snapshot) }}</pre>
        <p class="mt-3 text-sm text-slate-600">重试使用的模型配置（当前选定）：</p>
        <p class="mt-1 text-sm text-slate-700">{{ selectedConfig?.base_url || '未选择模型配置' }}（模型：{{ selectedConfig?.model_name || '未知' }}，配置版本 {{ selectedConfig?.config_revision ?? '未知' }}）</p>
        <p class="mt-3 text-sm text-slate-600">重试继续绑定原简历版本、岗位目标与类别/强度参数，不会使用当前简历内容重新生成；如需按当前简历重新运行，请关闭后重新发起定向优化。</p>
      </template>
      <template v-else-if="!task?.record">
        <p class="leading-6 text-slate-700">
          本次将发送当前结构化简历、未识别内容与所选岗位目标（{{ selectedTarget?.position_name }}），接收服务：{{ selectedConfig?.base_url }}
        </p>
        <p class="mt-2 text-sm leading-6 text-slate-600">模型服务政策和潜在费用由配置服务方决定。发送内容只用于当前岗位定向优化，不会自动写回当前简历；结果需逐条确认。</p>
        <div class="mt-4 grid gap-3 sm:grid-cols-2" data-testid="targeted-rules">
          <div>
            <label class="mb-1 block text-sm font-medium" for="targeted-category">岗位类别</label>
            <el-select id="targeted-category" v-model="optimizationCategory" class="w-full" aria-label="岗位类别" data-testid="targeted-category">
              <el-option v-for="category in JOB_CATEGORIES" :key="category" :label="category" :value="category" />
            </el-select>
            <p class="mt-1 text-xs text-slate-500">默认取版本默认类别（当前：{{ versionDefaultCategory }}）；本次选择只作用于该任务，不改版本默认值。</p>
          </div>
          <div>
            <label class="mb-1 block text-sm font-medium" for="targeted-strength">优化强度</label>
            <el-select id="targeted-strength" v-model="optimizationStrength" class="w-full" aria-label="优化强度" data-testid="targeted-strength">
              <el-option v-for="item in OPTIMIZATION_STRENGTHS" :key="item" :label="item" :value="item" />
            </el-select>
            <p class="mt-1 text-xs text-slate-500">{{ strengthHint(optimizationStrength) }}；默认中度。</p>
          </div>
        </div>
        <p class="mt-2 text-xs text-slate-500" data-testid="targeted-role-rule-scope-note">{{ ROLE_RULE_SCOPE_NOTE }}</p>
        <p class="mt-4 text-sm font-medium text-slate-700">实际发送文本预览：</p>
        <p v-if="previewLoading" class="mt-2 text-sm text-slate-500">正在读取最终发送预览…</p>
        <pre v-else class="mt-2 max-h-64 overflow-auto rounded-xl bg-slate-100 p-4 text-sm whitespace-pre-wrap">{{ finalPreview }}</pre>
        <el-checkbox v-model="allowIdentityInfo" class="mt-4">本次明确允许发送姓名、电话、邮箱或住址等直接身份信息</el-checkbox>
        <p v-if="task?.status" class="mt-3 text-sm text-slate-600">任务状态：{{ task.status }}</p>
        <p v-if="task?.error_category" role="alert" class="mt-3 text-sm text-rose-700">{{ task.error_category }}</p>
      </template>
      <template v-else>
        <p class="text-sm text-slate-600">岗位定向优化记录已保存，独立于当前简历内容与匹配记录；当前简历不会被自动覆盖。</p>
        <p class="mt-3 text-sm text-slate-700">优化后的简历文本与缺失关键词建议已显示在页面上方；请在「确认 AI 建议」中逐条接受、编辑或拒绝后才会写入。</p>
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
        <el-button
          v-if="!task?.record && !task && !retryPreview"
          type="primary"
          data-testid="confirm-targeted-send"
          :disabled="previewLoading"
          @click="confirm"
        >
          确认并发送
        </el-button>
      </template>
    </el-dialog>

    <SuggestionReviewDialog v-model="showSuggestionReview" />
  </main>
</template>
