<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useResumeStore } from '../stores/resume'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import {
  applyAtsActions,
  createAtsCheck,
  createAtsCheckTempFile,
  deleteAtsRecord,
  fetchAtsRecordPdf,
  fetchRetainedSourceFile,
  getAtsRecord,
  listAtsRecords,
} from '../domain/ats-api'
import type { AtsRecord, AtsRemediation, AtsSourceMode } from '../domain/ats-api'

const store = useResumeStore()
const versionsStore = useResumeVersionsStore()
const records = ref<AtsRecord[]>([])
const selected = ref<AtsRecord | null>(null)
const status = ref('')
const error = ref('')
const busy = ref(false)
const applying = ref(false)
const pendingDelete = ref<AtsRecord | null>(null)
const editingId = ref<string | null>(null)
const editText = ref('')
/** 结果区/整改区折叠开关：默认展开（E2E 断言检测项可见），用户可手动收起缩短长页 */
const resultOpen = ref(true)
const suggestionsOpen = ref(true)
// 版式来源选择（工单 12）：保留源文件（默认）/ 本次临时文件 / 纯文本
const sourceMode = ref<AtsSourceMode>('auto')
const tempFile = ref<File | null>(null)
const retainedSource = ref<{ filename: string; size: number } | null>(null)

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
    return '原始简历文本已修改或尚未解析，请先完成解析再进行 ATS 检测。'
  if (store.saveStatus !== 'saved') return '有未保存的修改，请先保存再进行 ATS 检测。'
  return ''
})

const sourceLabel = computed(() => {
  if (sourceMode.value === 'temp') return '检测来源：本次临时文件（仅本次读取、不保存）'
  if (sourceMode.value === 'text_only') return '检测来源：当前结构化简历 + 未识别内容（纯文本来源）'
  return retainedSource.value
    ? `检测来源：保留源文件：${retainedSource.value.filename}（默认）`
    : '检测来源：当前结构化简历 + 未识别内容（无保留源文件，将按纯文本检测）'
})

function sourceKindLabel(kind: AtsRecord['source_kind']): string {
  return { retained: '保留源文件', temp: '本次临时文件', text_only: '纯文本' }[kind] ?? kind
}

function remediationTestId(remediation: AtsRemediation): string {
  return `ats-remediation-${remediation.id.replace(/:/g, '-')}`
}

function staleLabel(record: AtsRecord): string {
  if (record.input_stale) return '基于旧内容'
  if (record.source_stale) return '基于旧内容（源文件已变化）'
  return ''
}

async function load() {
  error.value = ''
  await store.load()
  const versionId = versionsStore.selectedId
  if (versionId) {
    retainedSource.value = await fetchRetainedSourceFile(versionId).catch(() => null)
  }
  const body = await listAtsRecords().catch(() => null)
  if (body) {
    records.value = body.records
    if (!selected.value && body.records.length) selected.value = body.records[0]
  }
}

onMounted(load)

async function runCheck() {
  if (!canDetect.value) {
    error.value = detectHint.value || '无法发起 ATS 检测。'
    return
  }
  if (sourceMode.value === 'temp' && !tempFile.value) {
    error.value = '请先为本次检测选择 PDF 或 .docx 文件。'
    return
  }
  busy.value = true
  error.value = ''
  status.value = ''
  try {
    const record =
      sourceMode.value === 'temp'
        ? await createAtsCheckTempFile(tempFile.value!)
        : await createAtsCheck(sourceMode.value)
    records.value = [record, ...records.value]
    selected.value = record
    status.value = '检测完成：已生成一条 ATS 检测记录（完全本地执行，未调用模型、未外发简历）。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : 'ATS 检测失败。'
  } finally {
    busy.value = false
  }
}

function onTempFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  tempFile.value = input.files?.[0] ?? null
}

async function selectRecord(record: AtsRecord) {
  error.value = ''
  try {
    selected.value = await getAtsRecord(record.id)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取检测记录失败。'
  }
}

async function decide(record: AtsRecord, remediation: AtsRemediation, action: 'accept' | 'reject') {
  if (remediation.conflict?.blocked) {
    error.value = remediation.conflict.reason || '该建议存在冲突，无法处理。'
    return
  }
  applying.value = true
  error.value = ''
  status.value = ''
  try {
    const result = await applyAtsActions([
      { record_id: record.id, suggestion_id: remediation.id, action },
    ])
    status.value = result.wrote
      ? '已写入当前简历，生成一条修改历史。'
      : '已记录处理状态，未修改简历。'
    selected.value = await getAtsRecord(record.id)
    records.value = records.value.map((item) => (item.id === record.id ? selected.value! : item))
    if (result.wrote) await store.load()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '处理整改建议失败。'
  } finally {
    applying.value = false
  }
}

function beginEdit(remediation: AtsRemediation) {
  editingId.value = remediation.id
  editText.value = remediation.proposed_text
}

function cancelEdit() {
  editingId.value = null
  editText.value = ''
}

async function confirmEdit(record: AtsRecord, remediation: AtsRemediation) {
  if (!editText.value.trim()) {
    error.value = '编辑后的确认内容不能为空。'
    return
  }
  applying.value = true
  error.value = ''
  status.value = ''
  try {
    const result = await applyAtsActions([
      { record_id: record.id, suggestion_id: remediation.id, action: 'edit', text: editText.value },
    ])
    status.value = result.wrote
      ? '已按编辑内容写入当前简历，生成一条修改历史。'
      : '已记录处理状态，未修改简历。'
    cancelEdit()
    selected.value = await getAtsRecord(record.id)
    records.value = records.value.map((item) => (item.id === record.id ? selected.value! : item))
    if (result.wrote) await store.load()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '写入编辑内容失败。'
  } finally {
    applying.value = false
  }
}

async function confirmDelete() {
  const record = pendingDelete.value
  if (!record) return
  try {
    await deleteAtsRecord(record.id)
    records.value = records.value.filter((item) => item.id !== record.id)
    if (selected.value?.id === record.id) selected.value = records.value[0] ?? null
    status.value = '已永久删除该 ATS 检测记录，无法恢复。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '删除检测记录失败。'
  } finally {
    pendingDelete.value = null
  }
}

async function exportPdf(record: AtsRecord) {
  error.value = ''
  try {
    const blob = await fetchAtsRecordPdf(record.id)
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = 'offresume-ats-check.pdf'
    anchor.click()
    URL.revokeObjectURL(url)
    status.value = 'ATS 检测记录 PDF 已开始下载。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '导出 PDF 失败。'
  }
}
</script>

<template>
  <div class="stack" data-od-id="page-ats">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / ATS CHECK</div>
      <h1>ATS 检测</h1>
      <p class="page-lead">
        用户主动发起的本地 ATS 检测：完全在本机执行，不调用模型、不外发简历或联系方式，每次检测生成一条独立检测记录。
        文本检测输入为当前结构化简历与未识别内容；版式检测可使用该版本保留的导入源文件或本次临时选择的本地文件（仅本次读取、不保存）。
      </p>
      <p class="page-note">
        四个维度：格式规范、章节标题、字体与布局、特殊元素，逐项给分与依据。总分只对可检测维度取算术平均并显示覆盖情况；
        无法检测项既不计零分也不视为通过；不设 ATS 通过线或等级。
      </p>
    </header>

    <div v-if="status" role="status" data-testid="ats-status" class="status-bar status-ok">{{ status }}</div>
    <div v-if="error" role="alert" data-testid="ats-error" class="status-bar status-err">{{ error }}</div>

    <section v-if="!store.loading" class="panel" data-od-id="panel-ats-start">
      <div class="panel-head">
        <h2>发起 ATS 检测</h2>
        <el-button type="primary" data-testid="start-ats-check" :disabled="!canDetect || busy" :loading="busy" @click="runCheck">开始 ATS 检测</el-button>
      </div>
      <div class="panel-body stack-sm">
        <div class="row" data-testid="ats-source-mode">
          <span class="field-label">检测来源</span>
          <el-radio-group v-model="sourceMode" :disabled="busy">
            <el-radio-button value="auto" data-testid="ats-source-retained">保留源文件</el-radio-button>
            <el-radio-button value="temp" data-testid="ats-source-temp">本次临时文件</el-radio-button>
            <el-radio-button value="text_only" data-testid="ats-source-text">纯文本</el-radio-button>
          </el-radio-group>
          <span v-if="sourceMode === 'auto' && retainedSource" class="xs muted" data-testid="ats-retained-filename">{{ retainedSource.filename }}</span>
        </div>
        <p class="xs muted" data-testid="ats-source-label">{{ sourceLabel }}</p>
        <p v-if="sourceMode === 'auto' && !retainedSource" class="xs muted" data-testid="ats-no-retained-source">
          该版本未保留导入源文件：将按纯文本检测，字体与布局、图片/表格等版式项标记为「无法检测」。可在导入时选择保留源文件，或改用本次临时文件。
        </p>
        <div v-if="sourceMode === 'temp'" class="panel-inner">
          <div class="field">
            <label for="ats-temp-file">选择本次检测的 PDF 或 .docx 文件：</label>
            <input
              id="ats-temp-file"
              type="file"
              accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
              class="input"
              data-testid="ats-temp-file-input"
              @change="onTempFileChange"
            />
          </div>
          <p class="xs muted mt-2" data-testid="ats-temp-privacy-note">
            仅本次读取、不保存：临时文件只在本机内存中解析一次，不会持久化到本地数据，也不会发送到任何外部服务。
          </p>
          <p v-if="tempFile" class="xs dim mt-1" data-testid="ats-temp-file-name">已选择：{{ tempFile.name }}</p>
        </div>
        <p class="xs muted">没有可检测版式来源时，字体与布局、图片、表格、文本框等版式项标记为「无法检测」，只给出修正说明，不提供结构化写回。</p>
        <p v-if="detectHint" class="small muted">{{ detectHint }}</p>
        <p v-if="records.length" class="xs muted">已有 {{ records.length }} 条独立 ATS 检测记录；重复检测保留多条历史，可单独导出 PDF 或删除。</p>
      </div>
    </section>

    <section v-if="selected" aria-label="检测结果" class="stack">
      <div class="panel" data-od-id="panel-ats-result">
        <div class="panel-head">
          <h2>检测结果</h2>
          <div class="row">
            <span class="xs muted">检测时间：{{ selected.created_at.slice(0, 19).replace('T', ' ') }}<span v-if="selected.resume_name"> · 版本：{{ selected.resume_name }}</span></span>
            <span v-if="staleLabel(selected)" class="tag tag-warn" data-testid="ats-result-stale">{{ staleLabel(selected) }}</span>
            <el-button size="small" text data-testid="ats-result-toggle" :aria-expanded="resultOpen" @click="resultOpen = !resultOpen">
              {{ resultOpen ? '收起' : '展开' }}
            </el-button>
          </div>
        </div>
        <div v-show="resultOpen" class="panel-body stack">
          <p class="xs muted" data-testid="ats-record-source">本次检测来源：{{ selected.source?.label || selected.analysis.source.label }}</p>
          <p v-if="selected.source?.mismatch_hint" role="status" class="status-bar status-warn" data-testid="ats-mismatch-hint">{{ selected.source.mismatch_hint }}</p>
          <div class="row-between">
            <div class="hero-score" data-testid="ats-composite"><span class="label">总分：</span><span class="value" :class="selected.analysis.composite.score === null ? 'text-val' : ''">{{ selected.analysis.composite.score === null ? '无可检测维度' : selected.analysis.composite.score }}</span></div>
            <div class="stack-sm right">
              <span class="small dim">可检测维度 {{ selected.analysis.composite.detectable_dimensions }}/{{ selected.analysis.composite.total_dimensions }} 的算术平均；不设通过线或等级。</span>
              <span class="xs muted" data-testid="ats-coverage">覆盖：可检测维度 {{ selected.analysis.coverage.dimensions_detectable }}/{{ selected.analysis.coverage.dimensions_total }} · 可检测项 {{ selected.analysis.coverage.items_detectable }}/{{ selected.analysis.coverage.items_total }}</span>
            </div>
          </div>
          <div class="grid-2">
            <article
              v-for="dimension in selected.analysis.dimensions"
              :key="dimension.key"
              class="stat"
              :data-testid="`ats-dimension-${dimension.key}`"
            >
              <div class="stat-name">
                <span>{{ dimension.title }}</span>
                <span class="tag" :class="dimension.status === 'detectable' ? 'tag-ok' : 'tag-warn'">{{ dimension.status === 'detectable' ? '可检测' : '无法检测' }}</span>
              </div>
              <p v-if="dimension.score === null" class="stat-value text-val">无法检测</p>
              <p v-else class="stat-value">{{ dimension.score }}<span class="unit">分</span></p>
              <div
                class="meter"
                :data-band="dimension.score === null ? 'na' : dimension.score >= 80 ? 'good' : dimension.score >= 60 ? 'warn' : 'bad'"
                role="img"
                :aria-label="`分值 ${dimension.score ?? '无法评估'}`"
              >
                <span
                  v-for="cell in 10"
                  :key="cell"
                  class="meter-cell"
                  :class="dimension.score !== null && cell <= Math.round(dimension.score / 10) ? 'on' : ''"
                ></span>
              </div>
              <p class="xs muted">可检测项 {{ dimension.coverage.detectable }}/{{ dimension.coverage.total }}</p>
              <ul class="stat-evidence">
                <li
                  v-for="item in dimension.items"
                  :key="item.key"
                  :data-testid="`ats-item-${dimension.key}-${item.key}`"
                >
                  <div class="row-between">
                    <span class="small">{{ item.title }}</span>
                    <span v-if="item.score === null" class="tag tag-warn">无法检测</span>
                    <span v-else class="mono" :style="{ color: item.score >= 100 ? 'var(--success)' : 'var(--danger)' }">{{ item.score }} 分</span>
                  </div>
                  <ul class="bullets mt-1">
                    <li v-for="(line, index) in item.evidence" :key="index">{{ line }}</li>
                  </ul>
                  <p v-if="item.guidance" class="xs mt-1" style="color: var(--fg-2)">修正说明：{{ item.guidance }}</p>
                </li>
              </ul>
            </article>
          </div>
        </div>
      </div>

      <div class="panel" data-od-id="panel-ats-suggestions">
        <div class="panel-head">
          <h2>文本整改建议</h2>
          <el-button size="small" text data-testid="ats-suggestions-toggle" :aria-expanded="suggestionsOpen" @click="suggestionsOpen = !suggestionsOpen">
            {{ suggestionsOpen ? '收起' : '展开' }}
          </el-button>
        </div>
        <div v-show="suggestionsOpen" class="panel-body">
          <p class="small dim mb-3">由本地规则生成，可逐条接受、拒绝或编辑；只有接受或编辑写入时才生成修改历史。图片、表格、字体等纯版式问题只给修正说明，不提供结构化写回。</p>
          <p v-if="!selected.remediations.length" class="small muted">没有可写回的文本整改建议。</p>
          <ul v-else aria-label="文本整改建议列表">
            <li
              v-for="remediation in selected.remediations"
              :key="remediation.id"
              class="list-row"
              style="display: block"
              :data-testid="remediationTestId(remediation)"
            >
              <div class="row-between">
                <div class="grow">
                  <div class="list-title">
                    <span>{{ remediation.location }} · {{ remediation.title }}</span>
                    <span
                      class="tag"
                      :class="{
                        'tag-info': remediation.state === 'pending',
                        'tag-ok': remediation.state === 'accepted',
                        'tag-danger': remediation.state === 'rejected',
                        'tag-accent': remediation.state === 'edited',
                      }"
                      :data-testid="`ats-state-${remediation.state}`"
                    >{{ { pending: '待处理', accepted: '已接受', rejected: '已拒绝', edited: '已编辑' }[remediation.state ?? 'pending'] }}</span>
                  </div>
                  <div class="compare-cols mt-2">
                    <div>
                      <div class="field-label">原始文本</div>
                      <p class="small dim" style="white-space: pre-wrap">{{ remediation.original_text }}</p>
                    </div>
                    <div>
                      <div class="field-label">建议</div>
                      <p class="small dim" style="white-space: pre-wrap">{{ remediation.proposed_text }}</p>
                    </div>
                  </div>
                  <p v-if="remediation.conflict?.blocked" class="xs mt-2" style="color: var(--danger)" data-testid="ats-remediation-conflict">
                    {{ remediation.conflict.reason }}
                  </p>
                </div>
                <div v-if="remediation.state === 'pending'" class="list-actions">
                  <el-button
                    size="small"
                    type="primary"
                    :loading="applying"
                    :disabled="Boolean(remediation.conflict?.blocked)"
                    :data-testid="`${remediationTestId(remediation)}-accept`"
                    @click="decide(selected, remediation, 'accept')"
                  >
                    接受
                  </el-button>
                  <el-button
                    size="small"
                    :loading="applying"
                    :disabled="Boolean(remediation.conflict?.blocked)"
                    :data-testid="`${remediationTestId(remediation)}-reject`"
                    @click="decide(selected, remediation, 'reject')"
                  >
                    拒绝
                  </el-button>
                  <el-button
                    size="small"
                    :loading="applying"
                    :disabled="Boolean(remediation.conflict?.blocked)"
                    :data-testid="`${remediationTestId(remediation)}-edit`"
                    @click="beginEdit(remediation)"
                  >
                    编辑
                  </el-button>
                </div>
              </div>
              <div v-if="editingId === remediation.id" class="mt-3" style="border-top: 1px solid var(--border-soft); padding-top: 12px">
                <label class="field-label" :for="`ats-edit-${remediation.id}`">编辑后的确认内容：</label>
                <textarea
                  :id="`ats-edit-${remediation.id}`"
                  v-model="editText"
                  rows="3"
                  class="textarea mt-1"
                  :data-testid="`${remediationTestId(remediation)}-edit-text`"
                ></textarea>
                <div class="row mt-2">
                  <el-button size="small" data-testid="ats-edit-cancel" @click="cancelEdit">取消</el-button>
                  <el-button
                    size="small"
                    type="primary"
                    :loading="applying"
                    :data-testid="`${remediationTestId(remediation)}-edit-confirm`"
                    @click="confirmEdit(selected, remediation)"
                  >
                    确认写入
                  </el-button>
                </div>
              </div>
            </li>
          </ul>
        </div>
      </div>
    </section>

    <section class="panel" data-od-id="list-ats-records">
      <div class="panel-head">
        <h2>ATS 检测记录</h2>
      </div>
      <div class="panel-body">
        <div v-if="!records.length" class="empty">尚无 ATS 检测记录；发起一次检测后会在这里按时间倒序保留多条历史。</div>
        <ul v-else aria-label="ATS 检测记录列表">
          <li
            v-for="record in records"
            :key="record.id"
            class="list-row"
            data-testid="ats-record-item"
          >
            <div class="grow">
              <p class="list-meta">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span>
              </p>
              <div class="list-title">
                <span>总分：<span class="mono">{{ record.analysis.composite.score === null ? '无可检测维度' : record.analysis.composite.score }}</span></span>
                <span class="tag tag-noicon">可检测项 {{ record.analysis.coverage.items_detectable }}/{{ record.analysis.coverage.items_total }}</span>
                <span class="tag tag-noicon">{{ sourceKindLabel(record.source_kind) }}<template v-if="record.source_name">（{{ record.source_name }}）</template></span>
                <span v-if="staleLabel(record)" class="tag tag-warn" data-testid="ats-record-stale">{{ staleLabel(record) }}</span>
              </div>
              <p class="list-meta" data-testid="ats-record-source-label">{{ record.source?.label || record.analysis.source.label }}</p>
            </div>
            <div class="list-actions">
              <el-button size="small" :data-testid="`ats-record-view-${record.id}`" @click="selectRecord(record)">查看</el-button>
              <el-button size="small" :data-testid="`ats-record-pdf-${record.id}`" @click="exportPdf(record)">导出 PDF</el-button>
              <el-button size="small" type="danger" :data-testid="`ats-record-delete-${record.id}`" @click="pendingDelete = record">删除</el-button>
            </div>
          </li>
        </ul>
      </div>
    </section>

    <el-dialog v-model="pendingDelete" title="永久删除 ATS 检测记录" width="min(480px, 92vw)" :close-on-click-modal="false">
      <div data-testid="ats-delete-dialog">
        <p class="small dim">
          确认永久删除该 ATS 检测记录吗？删除后无法恢复，该记录的评分、依据与整改建议将一并移除。当前简历与其他记录不受影响。
        </p>
      </div>
      <template #footer>
        <el-button @click="pendingDelete = null">取消</el-button>
        <el-button type="danger" data-testid="ats-delete-confirm" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>
