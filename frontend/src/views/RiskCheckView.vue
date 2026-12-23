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
import type { RiskFinding, RiskFindingState, RiskRecord } from '../domain/risk-api'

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
  <div class="stack" data-od-id="page-risk">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / RISK CHECK</div>
      <h1>风险检测</h1>
      <p class="page-lead">
        用户主动发起的本地风险与合规检测：完全在本机执行，不调用模型、不创建 AI 任务、不外发简历或检测结果。
        检测只扫描当前选中简历版本的当前有效结构化内容与未识别内容；过期结构化内容不能发起新检测。
      </p>
      <p class="page-note">
        固定六类规则：时间断层、经历矛盾、疑似夸大、敏感信息、歧视性信息、缺乏佐证。
        每条问题展示规则类别、规则版本、命中证据与位置、提示原因、适用限制与修正建议，以及高/中/低等级或「无法判断」；
        无法判断不计入等级数量，也不代表通过或失败。检测不会自动修改简历。
      </p>
    </header>

    <div v-if="status" role="status" data-testid="risk-status" class="status-bar status-ok">{{ status }}</div>
    <div v-if="error" role="alert" data-testid="risk-error" class="status-bar status-err">{{ error }}</div>

    <section v-if="!store.loading" class="panel" data-od-id="panel-risk-start">
      <div class="panel-head">
        <h2>发起风险检测</h2>
        <el-button type="primary" data-testid="start-risk-check" :disabled="!canDetect || busy" :loading="busy" @click="runCheck">开始风险检测</el-button>
      </div>
      <div class="panel-body stack-sm">
        <dl class="kv">
          <dt>检测输入</dt>
          <dd>当前结构化简历 + 未识别内容（不含原始简历文本）。</dd>
          <dt>执行方式</dt>
          <dd>完全本地 · 不调用模型 · 不创建生成任务</dd>
        </dl>
        <p class="xs muted">检测结果保存输入快照与规则版本；重新检测创建新记录，不继承旧记录的处理状态。</p>
        <p v-if="detectHint" class="small muted">{{ detectHint }}</p>
        <p v-if="records.length" class="xs muted">已有 {{ records.length }} 条独立风险检测记录；重复检测保留多条历史，可单独删除。</p>
      </div>
    </section>

    <section v-if="selected" aria-label="检测结果" class="stack">
      <div class="panel" data-od-id="panel-risk-result">
        <div class="panel-head">
          <h2>检测结果</h2>
          <div class="row">
            <span class="xs muted">检测时间：{{ selected.created_at.slice(0, 19).replace('T', ' ') }}<span v-if="selected.resume_name"> · 版本：{{ selected.resume_name }}</span></span>
            <span class="xs muted" data-testid="risk-rule-version">规则版本：{{ selected.rule_version }}</span>
            <span v-if="staleLabel(selected)" class="tag tag-warn" data-testid="risk-result-stale">{{ staleLabel(selected) }}</span>
          </div>
        </div>
        <div class="panel-body stack">
          <div class="row" data-testid="risk-level-totals">
            <span class="prio prio-high">高 {{ selected.results.level_totals['高'] }}</span>
            <span class="prio prio-medium">中 {{ selected.results.level_totals['中'] }}</span>
            <span class="prio prio-low">低 {{ selected.results.level_totals['低'] }}</span>
            <span class="prio prio-unknown" data-testid="risk-undecidable-count">无法判断 {{ selected.results.undecidable_count }}</span>
            <span class="xs muted">无法判断不计入高/中/低数量，也不代表通过或失败；等级只表示处理优先级，不是招聘结论。</span>
          </div>
          <p v-if="!selected.results.findings.length" class="small muted">本次检测没有命中任何规则。</p>
          <ul v-else aria-label="风险问题列表">
            <li
              v-for="finding in selected.results.findings"
              :key="finding.id"
              class="list-row"
              style="display: block"
              :data-testid="`risk-finding-${finding.id}`"
            >
              <div class="row-between">
                <div class="list-title">
                  <span>{{ finding.category }}</span>
                  <span
                    class="prio"
                    :class="finding.level === '高' ? 'prio-high' : finding.level === '中' ? 'prio-medium' : finding.level === '低' ? 'prio-low' : 'prio-unknown'"
                    :data-testid="`risk-level-${finding.id}`"
                  >{{ finding.level }}</span>
                  <span class="xs muted mono" :data-testid="`risk-finding-rule-${finding.id}`">规则 {{ finding.rule_id }} · {{ finding.rule_version }}</span>
                </div>
                <span class="tag" :class="finding.state ? 'tag-ok' : 'tag-noicon'" :data-testid="`risk-state-${finding.id}`">{{ finding.state ?? '未处理' }}</span>
              </div>
              <dl class="kv mt-3">
                <dt>证据</dt>
                <dd :data-testid="`risk-evidence-${finding.id}`">{{ finding.evidence }}</dd>
                <dt>位置</dt>
                <dd :data-testid="`risk-location-${finding.id}`">{{ locationLabel(finding) }}</dd>
                <dt>原因</dt>
                <dd>{{ finding.reason }}</dd>
                <dt>适用限制</dt>
                <dd>{{ finding.limits }}</dd>
                <dt>建议</dt>
                <dd style="color: var(--accent)">{{ finding.suggestion }}</dd>
              </dl>
              <p
                v-if="finding.level === '无法判断'"
                class="xs mt-2"
                style="color: var(--accent)"
                :data-testid="`risk-undecidable-reason-${finding.id}`"
              >
                无法判断原因：{{ finding.undecidable_reason || '内容不足以可靠判断' }}；不计入等级数量，也不代表通过。
              </p>
              <div class="row mt-3">
                <div class="row" :data-testid="`risk-state-actions-${finding.id}`">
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
                <div style="width: 220px">
                  <el-input
                    :model-value="finding.note ?? ''"
                    size="small"
                    placeholder="备注（先选择状态）"
                    :disabled="!finding.state || acting"
                    :aria-label="`处理备注 ${finding.id}`"
                    :data-testid="`risk-note-${finding.id}`"
                    @update:model-value="(value: string) => { finding.note = value }"
                  />
                </div>
                <el-button
                  v-if="finding.state"
                  size="small"
                  :loading="acting"
                  :data-testid="`risk-note-save-${finding.id}`"
                  @click="saveNote(finding)"
                >
                  保存备注
                </el-button>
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
              <p class="xs muted mt-2">处理状态（已核实 / 计划修改 / 忽略）是你的处理决定，不代表系统确认问题真实性。</p>
            </li>
          </ul>
        </div>
      </div>
    </section>

    <section class="panel" data-od-id="list-risk-records">
      <div class="panel-head">
        <h2>风险检测记录</h2>
      </div>
      <div class="panel-body">
        <div v-if="!records.length" class="empty">尚无风险检测记录；发起一次检测后会在这里按时间倒序保留多条历史。</div>
        <ul v-else aria-label="风险检测记录列表">
          <li
            v-for="record in records"
            :key="record.id"
            class="list-row"
            data-testid="risk-record-item"
          >
            <div class="grow">
              <p class="list-meta">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span>
              </p>
              <div class="list-title">
                <span class="small dim">高 {{ record.results.level_totals['高'] }} · 中 {{ record.results.level_totals['中'] }} · 低 {{ record.results.level_totals['低'] }} · 无法判断 {{ record.results.undecidable_count }}</span>
                <span class="xs muted mono">规则 {{ record.rule_version }}</span>
                <span v-if="staleLabel(record)" class="tag tag-warn" data-testid="risk-record-stale">{{ staleLabel(record) }}</span>
              </div>
            </div>
            <div class="list-actions">
              <el-button size="small" :data-testid="`risk-record-view-${record.id}`" @click="selectRecord(record)">查看</el-button>
              <el-button size="small" type="danger" :data-testid="`risk-record-delete-${record.id}`" @click="pendingDelete = record">删除</el-button>
            </div>
          </li>
        </ul>
      </div>
    </section>

    <el-dialog v-model="pendingDelete" title="永久删除风险检测记录" width="min(480px, 92vw)" :close-on-click-modal="false">
      <div data-testid="risk-delete-dialog">
        <p class="small dim">
          确认永久删除该风险检测记录吗？删除后无法恢复，该记录的输入快照、检测结果与处理状态将一并移除。当前简历与其他记录不受影响。
        </p>
      </div>
      <template #footer>
        <el-button @click="pendingDelete = null">取消</el-button>
        <el-button type="danger" data-testid="risk-delete-confirm" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>
