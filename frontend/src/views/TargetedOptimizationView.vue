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
  retryPreview.value = false
  // 成功结果（含「确认 AI 建议」入口）保留在页面上；仅未产生记录时清空任务态
  if (!task.value?.record) task.value = null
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
  <div class="stack" data-od-id="page-targeted-optimization">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / TARGETED OPTIMIZATION</div>
      <h1>岗位定向优化</h1>
      <p class="page-lead">
        针对已保存岗位目标（JD）生成定向优化建议：发送当前结构化简历、未识别内容与所选 JD，优先按 JD 调整经历展示与内容重点。无需先做匹配；建议必须逐条确认后才写入当前简历版本。
      </p>
      <p class="page-note">
        缺失关键词与技能只作为待核实建议出现，不会直接写入简历；不同岗位目标的记录相互独立，可按目标筛选。
      </p>
    </header>

    <div v-if="status" role="status" class="status-bar status-ok">{{ status }}</div>
    <div v-if="error" role="alert" class="status-bar status-err">{{ error }}</div>

    <section v-if="!store.loading" class="panel" data-od-id="panel-targeted-start">
      <div class="panel-head">
        <h2>发起岗位定向优化</h2>
      </div>
      <div class="panel-body stack-sm">
        <dl class="kv">
          <dt>接收服务</dt><dd class="mono">{{ selectedConfig?.base_url || '尚未选择模型配置' }}</dd>
          <dt>发送范围</dt><dd>当前结构化简历、未识别内容、所选岗位目标（JD），以及按本次请求选择的直接身份信息。</dd>
          <dt>已选岗位目标：</dt><dd><span v-if="selectedTarget" class="tag tag-accent">{{ `${selectedTarget.position_name}${selectedTarget.company ? `（${selectedTarget.company}）` : ''}` }}</span><span v-else>尚未选择</span></dd>
          <dt>参数</dt><dd>岗位类别：{{ optimizationCategory }} · 优化强度：{{ optimizationStrength }}（发起对话框中可单次覆盖）</dd>
        </dl>
        <p v-if="startHint" class="xs muted">{{ startHint }}</p>
        <p class="xs muted">匹配分析是可选辅助；直接发起定向优化不要求已有匹配记录。</p>
        <div class="row-between">
          <span v-if="records.length" class="xs muted">已有 {{ records.length }} 条独立定向优化记录；不同岗位目标的结果互不覆盖。</span>
          <el-button type="primary" data-testid="start-targeted-button" :disabled="!canStart" @click="begin">发起定向优化</el-button>
        </div>
      </div>
    </section>

    <section v-if="task?.record" aria-label="定向优化结果" class="stack" data-od-id="panel-targeted-result">
      <div class="panel">
        <div class="panel-head">
          <h2>定向优化结果 · {{ task.record.target_snapshot.position_name }}</h2>
          <el-button size="small" @click="recover">恢复最近任务</el-button>
        </div>
        <div class="panel-body stack">
          <p class="small dim">建议已进入逐条确认流程；只有接受或编辑后的内容才会写入当前简历版本并生成修改历史。</p>
          <div class="grid-2">
            <div class="panel-inner">
              <div class="field-label mb-2">缺失关键词（仅作建议，需核实后经确认流程写入）</div>
              <ul class="bullets">
                <li v-for="item in task.record.output.missing_keywords" :key="`kw-${item}`" class="warn-bullet" data-testid="targeted-missing-keyword">{{ item }}</li>
                <li v-if="!task.record.output.missing_keywords.length" class="muted">无</li>
              </ul>
            </div>
            <div class="panel-inner">
              <div class="field-label mb-2">缺失硬技能（仅作建议）</div>
              <ul class="bullets">
                <li v-for="item in task.record.output.missing_skills" :key="`skill-${item}`" class="warn-bullet">{{ item }}</li>
                <li v-if="!task.record.output.missing_skills.length" class="muted">无</li>
              </ul>
            </div>
          </div>
          <div>
            <div class="field-label mb-2">优化后全文</div>
            <pre class="pre cn" data-testid="targeted-output-text">{{ task.record.output.resume_text }}</pre>
          </div>
          <div class="row">
            <el-button type="primary" data-testid="open-suggestion-review" @click="showSuggestionReview = true">
              确认 AI 建议（{{ suggestionsStore.counts.pending }} 待处理）
            </el-button>
          </div>
        </div>
      </div>
    </section>

    <section class="panel" data-od-id="panel-targeted-records">
      <div class="panel-head">
        <h2>定向优化记录</h2>
        <div class="row">
          <label class="xs muted" for="targeted-target-filter">按岗位目标筛选</label>
          <select
            id="targeted-target-filter"
            v-model="targetFilter"
            class="select"
            style="width: auto; min-height: 36px"
            aria-label="按岗位目标筛选定向优化记录"
            data-testid="targeted-target-filter"
            @change="refreshRecords"
          >
            <option value="">全部岗位目标</option>
            <option v-for="target in targetsStore.targets" :key="target.id" :value="target.id">{{ target.position_name }}</option>
          </select>
        </div>
      </div>
      <div class="panel-body">
        <p v-if="!filteredRecords.length" class="empty">尚无定向优化记录。</p>
        <ul v-else aria-label="定向优化记录列表">
          <li v-for="record in filteredRecords" :key="record.id" class="list-row" data-testid="targeted-record-item">
            <div class="grow">
              <div class="list-meta">{{ record.created_at.slice(0, 19).replace('T', ' ') }}<span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span></div>
              <div class="list-title">
                <span>{{ record.target_snapshot.position_name }}</span>
                <span v-if="staleLabel(record)" class="tag tag-warn" data-testid="targeted-record-stale">{{ staleLabel(record) }}</span>
              </div>
              <div class="small dim">原始文本版本 {{ record.raw_revision }} · 缺失关键词 {{ record.output.missing_keywords.length }} 个 · 待确认建议 {{ record.suggestions.filter((item) => item.state === 'pending').length }} 条</div>
            </div>
          </li>
        </ul>
        <p class="xs muted mt-3">定向优化记录与匹配记录相互独立；不提供跳过建议确认的「一键套用」。</p>
      </div>
    </section>

    <el-dialog v-model="open" title="确认岗位定向优化" width="min(760px, 92vw)" :close-on-click-modal="false">
      <template v-if="!task?.record && retryPreview">
        <p class="small dim">重试将创建新的定向优化任务，原任务状态保留不变。</p>
        <p class="mt-3 small dim">重试使用的输入（来自原任务快照）：</p>
        <pre class="pre mt-2">{{ retrySnapshotText(task?.input_snapshot) }}</pre>
        <p class="mt-3 small dim">重试使用的模型配置（当前选定）：</p>
        <p class="mt-1 small dim">{{ selectedConfig?.base_url || '未选择模型配置' }}（模型：{{ selectedConfig?.model_name || '未知' }}，配置版本 {{ selectedConfig?.config_revision ?? '未知' }}）</p>
        <p class="mt-3 small dim">重试继续绑定原简历版本、岗位目标与类别/强度参数，不会使用当前简历内容重新生成；如需按当前简历重新运行，请关闭后重新发起定向优化。</p>
      </template>
      <template v-else-if="!task?.record">
        <p class="small dim">本次将发送当前结构化简历、未识别内容与所选岗位目标（{{ selectedTarget?.position_name }}），接收服务：{{ selectedConfig?.base_url }}</p>
        <p class="mt-2 small muted">模型服务政策和潜在费用由配置服务方决定。发送内容只用于当前岗位定向优化，不会自动写回当前简历；结果需逐条确认。</p>
        <div class="grid-2 mt-3" data-testid="targeted-rules">
          <div class="field">
            <label for="targeted-category">岗位类别</label>
            <el-select id="targeted-category" v-model="optimizationCategory" class="w-full" aria-label="岗位类别" data-testid="targeted-category">
              <el-option v-for="category in JOB_CATEGORIES" :key="category" :label="category" :value="category" />
            </el-select>
            <p class="field-hint">默认取版本默认类别（当前：{{ versionDefaultCategory }}）；本次选择只作用于该任务，不改版本默认值。</p>
          </div>
          <div class="field">
            <label for="targeted-strength">优化强度</label>
            <el-select id="targeted-strength" v-model="optimizationStrength" class="w-full" aria-label="优化强度" data-testid="targeted-strength">
              <el-option v-for="item in OPTIMIZATION_STRENGTHS" :key="item" :label="item" :value="item" />
            </el-select>
            <p class="field-hint">{{ strengthHint(optimizationStrength) }}；默认中度。</p>
          </div>
        </div>
        <p class="mt-2 xs muted" data-testid="targeted-role-rule-scope-note">{{ ROLE_RULE_SCOPE_NOTE }}</p>
        <p class="mt-3 field-label">实际发送文本预览：</p>
        <p v-if="previewLoading" class="mt-2 small muted">正在读取最终发送预览…</p>
        <pre v-else class="pre mt-2">{{ finalPreview }}</pre>
        <el-checkbox v-model="allowIdentityInfo" class="mt-4">本次明确允许发送姓名、电话、邮箱或住址等直接身份信息</el-checkbox>
        <p v-if="task?.status" class="mt-3 small dim">任务状态：{{ task.status }}</p>
        <p v-if="task?.error_category" role="alert" class="mt-3 small" style="color: var(--danger)">{{ task.error_category }}</p>
      </template>
      <template v-else>
        <p class="small dim">岗位定向优化记录已保存，独立于当前简历内容与匹配记录；当前简历不会被自动覆盖。</p>
        <p class="mt-3 small dim">优化后的简历文本与缺失关键词建议已显示在页面上方；请在「确认 AI 建议」中逐条接受、编辑或拒绝后才会写入。</p>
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
  </div>
</template>
