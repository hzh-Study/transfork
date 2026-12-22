<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useResumeStore } from '../stores/resume'
import {
  RISK_FINDING_STATES,
  createRiskCheck,
  deleteRiskRecord,
  getRiskRecord,
  listRiskRecords,
  updateRiskFindingState,
} from '../domain/risk-api'
import type { RiskFinding, RiskFindingState, RiskLevel, RiskRecord } from '../domain/risk-api'

const router = useRouter()
const store = useResumeStore()
const records = ref<RiskRecord[]>([])
const selected = ref<RiskRecord | null>(null)
const status = ref('')
const error = ref('')
const busy = ref(false)
const acting = ref(false)
const pendingDelete = ref<RiskRecord | null>(null)

const canDetect = computed(
  () =>
    Boolean(store.resume) &&
    !store.isStale &&
    store.saveStatus === 'saved' &&
    store.resume?.parseStatus === 'parsed',
)
const detectHint = computed(() => {
  if (!store.resume) return '请先在「简历」页录入并保存简历。'
  if (store.isStale || store.resume.parseStatus !== 'parsed')
    return '原始简历文本已修改或尚未解析，请先完成解析再进行风险检测。'
  if (store.saveStatus !== 'saved') return '有未保存的修改，请先保存再进行风险检测。'
  return ''
})

function levelClass(level: RiskLevel): string {
  if (level === '高') return 'bg-rose-100 text-rose-800'
  if (level === '中') return 'bg-amber-100 text-amber-800'
  if (level === '低') return 'bg-sky-100 text-sky-800'
  return 'bg-violet-100 text-violet-800'
}

function locationLabel(finding: RiskFinding): string {
  const loc = finding.location
  if (loc.segment_index !== null && loc.segment_index !== undefined) {
    return `未识别内容 · 第 ${loc.segment_index + 1} 段`
  }
  const title = loc.section_title || loc.section_type || '未知模块'
  if (loc.entry_index !== null && loc.entry_index !== undefined) {
    return `${title} · 条目 ${loc.entry_index + 1}`
  }
  return title
}

function staleLabel(record: RiskRecord): string {
  return record.input_stale ? '基于旧内容' : ''
}

async function load() {
  error.value = ''
  await store.load()
  const body = await listRiskRecords().catch(() => null)
  if (body) {
    records.value = body.records
    if (!selected.value && body.records.length) selected.value = body.records[0]
  }
}

onMounted(load)

async function runCheck() {
  if (!canDetect.value) {
    error.value = detectHint.value || '无法发起风险检测。'
    return
  }
  busy.value = true
  error.value = ''
  status.value = ''
  try {
    const record = await createRiskCheck()
    records.value = [record, ...records.value]
    selected.value = record
    status.value = '检测完成：已生成一条风险检测记录（完全本地执行，未调用模型、未外发简历）。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '风险检测失败。'
  } finally {
    busy.value = false
  }
}

async function selectRecord(record: RiskRecord) {
  error.value = ''
  try {
    selected.value = await getRiskRecord(record.id)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取风险检测记录失败。'
  }
}

async function setState(finding: RiskFinding, state: RiskFindingState | null) {
  if (!selected.value) return
  acting.value = true
  error.value = ''
  status.value = ''
  try {
    const updated = await updateRiskFindingState(selected.value.id, finding.id, {
      state,
      note: state === null ? null : (finding.note ?? ''),
    })
    selected.value = updated
    records.value = records.value.map((item) => (item.id === updated.id ? updated : item))
    status.value =
      state === null
        ? '已清除该条的处理状态；原始检测结果不变。'
        : `已标记「${state}」。处理状态是你的决定，不代表系统确认问题真实性。`
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '设置处理状态失败。'
  } finally {
    acting.value = false
  }
}

async function saveNote(finding: RiskFinding) {
  if (!selected.value || !finding.state) return
  acting.value = true
  error.value = ''
  try {
    const updated = await updateRiskFindingState(selected.value.id, finding.id, {
      state: finding.state,
      note: finding.note ?? '',
    })
    selected.value = updated
    records.value = records.value.map((item) => (item.id === updated.id ? updated : item))
    status.value = '备注已保存。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '保存备注失败。'
  } finally {
    acting.value = false
  }
}

function jumpToEntry(finding: RiskFinding) {
  const loc = finding.location
  router.push({
    path: '/',
    query: {
      section: loc.section_type ?? '',
      entry: loc.entry_index !== null && loc.entry_index !== undefined ? String(loc.entry_index) : '',
    },
  })
}

async function confirmDelete() {
  const record = pendingDelete.value
  if (!record) return
  try {
    await deleteRiskRecord(record.id)
    records.value = records.value.filter((item) => item.id !== record.id)
    if (selected.value?.id === record.id) selected.value = records.value[0] ?? null
    status.value = '已永久删除该风险检测记录及其输入快照，无法恢复。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '删除风险检测记录失败。'
  } finally {
    pendingDelete.value = null
  }
}
</script>

<template>
  <main class="mx-auto min-h-screen max-w-6xl px-5 py-12 sm:px-8">
    <header class="mb-8 border-b border-slate-200 pb-6">
      <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
      <h1 class="text-3xl font-semibold tracking-tight text-slate-900">风险检测</h1>
      <p class="mt-2 max-w-3xl text-slate-600">
        用户主动发起的本地风险与合规检测：完全在本机执行，不调用模型、不创建 AI 任务、不外发简历或检测结果。
        检测只扫描当前选中简历版本的当前有效结构化内容与未识别内容；过期结构化内容不能发起新检测。
      </p>
      <p class="mt-4 text-sm text-slate-500">
        固定六类规则：时间断层、经历矛盾、疑似夸大、敏感信息、歧视性信息、缺乏佐证。
        每条问题展示规则类别、规则版本、命中证据与位置、提示原因、适用限制与修正建议，以及高/中/低等级或「无法判断」；
        无法判断不计入等级数量，也不代表通过或失败。检测不会自动修改简历。
      </p>
    </header>

    <p v-if="status" role="status" data-testid="risk-status" class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{{ status }}</p>
    <p v-if="error" role="alert" data-testid="risk-error" class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{{ error }}</p>

    <section v-if="!store.loading" class="mb-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0">
          <h2 class="text-lg font-semibold text-slate-900">发起风险检测</h2>
          <p class="mt-1 text-sm text-slate-600">检测输入：当前结构化简历 + 未识别内容（不含原始简历文本）。</p>
          <p class="mt-2 text-xs text-slate-500">检测结果保存输入快照与规则版本；重新检测创建新记录，不继承旧记录的处理状态。</p>
        </div>
        <el-button type="primary" data-testid="start-risk-check" :disabled="!canDetect || busy" :loading="busy" @click="runCheck">开始风险检测</el-button>
      </div>
      <p v-if="detectHint" class="mt-3 text-sm text-slate-500">{{ detectHint }}</p>
      <p v-if="records.length" class="mt-4 text-sm text-slate-500">已有 {{ records.length }} 条独立风险检测记录；重复检测保留多条历史，可单独删除。</p>
    </section>

    <section v-if="selected" aria-label="检测结果" class="space-y-6">
      <article class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 class="text-lg font-semibold text-slate-900">检测结果</h2>
            <p class="mt-1 text-xs text-slate-500">
              检测时间：{{ selected.created_at.slice(0, 19).replace('T', ' ') }}
              <span v-if="selected.resume_name"> · 版本：{{ selected.resume_name }}</span>
              <span
                v-if="staleLabel(selected)"
                class="ml-2 rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800"
                data-testid="risk-result-stale"
              >{{ staleLabel(selected) }}</span>
            </p>
            <p class="mt-1 text-xs text-slate-500" data-testid="risk-rule-version">规则版本：{{ selected.rule_version }}</p>
          </div>
        </div>
        <div class="mt-4 flex flex-wrap items-center gap-3" data-testid="risk-level-totals">
          <span class="rounded-full bg-rose-100 px-3 py-1 text-sm font-medium text-rose-800">高 {{ selected.results.level_totals['高'] }}</span>
          <span class="rounded-full bg-amber-100 px-3 py-1 text-sm font-medium text-amber-800">中 {{ selected.results.level_totals['中'] }}</span>
          <span class="rounded-full bg-sky-100 px-3 py-1 text-sm font-medium text-sky-800">低 {{ selected.results.level_totals['低'] }}</span>
          <span class="rounded-full bg-violet-100 px-3 py-1 text-sm font-medium text-violet-800" data-testid="risk-undecidable-count">
            无法判断 {{ selected.results.undecidable_count }}
          </span>
        </div>
        <p class="mt-2 text-xs text-slate-500">无法判断不计入高/中/低数量，也不代表通过或失败；等级只表示处理优先级，不是招聘结论。</p>

        <p v-if="!selected.results.findings.length" class="mt-4 text-sm text-slate-500">本次检测没有命中任何规则。</p>
        <ul v-else class="mt-5 space-y-4" aria-label="风险问题列表">
          <li
            v-for="finding in selected.results.findings"
            :key="finding.id"
            class="rounded-xl border border-slate-200 p-4"
            :data-testid="`risk-finding-${finding.id}`"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0">
                <p class="text-sm font-semibold text-slate-900">
                  {{ finding.category }}
                  <span class="ml-2 rounded-full px-2 py-0.5 text-xs font-medium" :class="levelClass(finding.level)" :data-testid="`risk-level-${finding.id}`">
                    {{ finding.level }}
                  </span>
                  <span class="ml-2 text-xs font-normal text-slate-400" :data-testid="`risk-finding-rule-${finding.id}`">
                    规则 {{ finding.rule_id }} · {{ finding.rule_version }}
                  </span>
                </p>
                <p class="mt-2 text-sm text-slate-700" :data-testid="`risk-evidence-${finding.id}`">
                  <span class="text-slate-400">证据：</span>{{ finding.evidence }}
                </p>
                <p class="mt-1 text-xs text-slate-500" :data-testid="`risk-location-${finding.id}`">位置：{{ locationLabel(finding) }}</p>
                <p class="mt-2 text-sm text-slate-600">原因：{{ finding.reason }}</p>
                <p class="mt-1 text-xs text-slate-500">适用限制：{{ finding.limits }}</p>
                <p class="mt-1 text-sm text-teal-800">建议：{{ finding.suggestion }}</p>
                <p
                  v-if="finding.level === '无法判断'"
                  class="mt-2 text-xs text-violet-700"
                  :data-testid="`risk-undecidable-reason-${finding.id}`"
                >
                  无法判断原因：{{ finding.undecidable_reason || '内容不足以可靠判断' }}；不计入等级数量，也不代表通过。
                </p>
                <el-button
                  v-if="finding.location.section_type"
                  size="small"
                  text
                  type="primary"
                  :data-testid="`risk-jump-${finding.id}`"
                  @click="jumpToEntry(finding)"
                >
                  去简历对应条目修改
                </el-button>
              </div>
              <div class="flex shrink-0 flex-col items-end gap-2">
                <span
                  class="rounded-full px-2 py-0.5 text-xs font-medium"
                  :class="finding.state ? 'bg-teal-100 text-teal-800' : 'bg-slate-100 text-slate-600'"
                  :data-testid="`risk-state-${finding.id}`"
                >
                  {{ finding.state ?? '未处理' }}
                </span>
                <div class="flex flex-wrap justify-end gap-1" :data-testid="`risk-state-actions-${finding.id}`">
                  <el-button
                    v-for="state in RISK_FINDING_STATES"
                    :key="state"
                    size="small"
                    :type="finding.state === state ? 'primary' : 'default'"
                    :loading="acting"
                    :data-testid="`risk-state-${state}-${finding.id}`"
                    @click="setState(finding, finding.state === state ? null : state)"
                  >
                    {{ state }}
                  </el-button>
                </div>
                <div class="w-44">
                  <el-input
                    :model-value="finding.note ?? ''"
                    size="small"
                    placeholder="备注（先选择状态）"
                    :disabled="!finding.state || acting"
                    :aria-label="`处理备注 ${finding.id}`"
                    :data-testid="`risk-note-${finding.id}`"
                    @update:model-value="(value: string) => { finding.note = value }"
                  />
                  <el-button
                    v-if="finding.state"
                    size="small"
                    class="mt-1"
                    :loading="acting"
                    :data-testid="`risk-note-save-${finding.id}`"
                    @click="saveNote(finding)"
                  >
                    保存备注
                  </el-button>
                </div>
              </div>
            </div>
          </li>
        </ul>
        <p class="mt-4 text-xs text-slate-500">处理状态（已核实 / 计划修改 / 忽略）是你的处理决定，不代表系统确认问题真实性。</p>
      </article>
    </section>

    <section class="mt-10 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 class="text-lg font-semibold text-slate-900">风险检测记录</h2>
      <p v-if="!records.length" class="mt-4 text-sm text-slate-500">尚无风险检测记录；发起一次检测后会在这里按时间倒序保留多条历史。</p>
      <ul v-else class="mt-4 space-y-3" aria-label="风险检测记录列表">
        <li
          v-for="record in records"
          :key="record.id"
          class="rounded-xl border border-slate-200 p-4"
          data-testid="risk-record-item"
        >
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p class="text-xs font-medium text-slate-500">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span>
              </p>
              <p class="mt-1 text-sm text-slate-700">
                高 {{ record.results.level_totals['高'] }} · 中 {{ record.results.level_totals['中'] }}
                · 低 {{ record.results.level_totals['低'] }} · 无法判断 {{ record.results.undecidable_count }}
                · 规则 {{ record.rule_version }}
              </p>
              <span
                v-if="staleLabel(record)"
                class="mt-1 inline-block rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800"
                data-testid="risk-record-stale"
              >{{ staleLabel(record) }}</span>
            </div>
            <div class="flex flex-wrap gap-2">
              <el-button size="small" :data-testid="`risk-record-view-${record.id}`" @click="selectRecord(record)">查看</el-button>
              <el-button size="small" type="danger" :data-testid="`risk-record-delete-${record.id}`" @click="pendingDelete = record">删除</el-button>
            </div>
          </div>
        </li>
      </ul>
    </section>

    <el-dialog v-model="pendingDelete" title="永久删除风险检测记录" width="min(480px, 92vw)" :close-on-click-modal="false">
      <div data-testid="risk-delete-dialog">
        <p class="leading-6 text-slate-700">
          确认永久删除该风险检测记录吗？删除后无法恢复，该记录的输入快照、检测结果与处理状态将一并移除。当前简历与其他记录不受影响。
        </p>
      </div>
      <template #footer>
        <el-button @click="pendingDelete = null">取消</el-button>
        <el-button type="danger" data-testid="risk-delete-confirm" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </main>
</template>
