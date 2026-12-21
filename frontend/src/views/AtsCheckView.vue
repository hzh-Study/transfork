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
  <main class="mx-auto min-h-screen max-w-6xl px-5 py-12 sm:px-8">
    <header class="mb-8 border-b border-slate-200 pb-6">
      <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
      <h1 class="text-3xl font-semibold tracking-tight text-slate-900">ATS 检测</h1>
      <p class="mt-2 max-w-3xl text-slate-600">
        用户主动发起的本地 ATS 检测：完全在本机执行，不调用模型、不外发简历或联系方式，每次检测生成一条独立检测记录。
        文本检测输入为当前结构化简历与未识别内容；版式检测可使用该版本保留的导入源文件或本次临时选择的本地文件（仅本次读取、不保存）。
      </p>
      <p class="mt-4 text-sm text-slate-500">
        四个维度：格式规范、章节标题、字体与布局、特殊元素，逐项给分与依据。总分只对可检测维度取算术平均并显示覆盖情况；
        无法检测项既不计零分也不视为通过；不设 ATS 通过线或等级。
      </p>
    </header>

    <p v-if="status" role="status" data-testid="ats-status" class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{{ status }}</p>
    <p v-if="error" role="alert" data-testid="ats-error" class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{{ error }}</p>

    <section v-if="!store.loading" class="mb-8 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0">
          <h2 class="text-lg font-semibold text-slate-900">发起 ATS 检测</h2>
          <p class="mt-1 text-sm text-slate-600" data-testid="ats-source-label">{{ sourceLabel }}</p>
          <div class="mt-3 flex flex-wrap items-center gap-4" data-testid="ats-source-mode">
            <el-radio-group v-model="sourceMode" :disabled="busy">
              <el-radio-button value="auto" data-testid="ats-source-retained">保留源文件</el-radio-button>
              <el-radio-button value="temp" data-testid="ats-source-temp">本次临时文件</el-radio-button>
              <el-radio-button value="text_only" data-testid="ats-source-text">纯文本</el-radio-button>
            </el-radio-group>
            <span v-if="sourceMode === 'auto' && retainedSource" class="text-xs text-slate-500" data-testid="ats-retained-filename">
              {{ retainedSource.filename }}
            </span>
          </div>
          <div v-if="sourceMode === 'auto' && !retainedSource" class="mt-2 text-xs text-slate-500" data-testid="ats-no-retained-source">
            该版本未保留导入源文件：将按纯文本检测，字体与布局、图片/表格等版式项标记为「无法检测」。可在导入时选择保留源文件，或改用本次临时文件。
          </div>
          <div v-if="sourceMode === 'temp'" class="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
            <label class="block text-sm font-medium text-slate-700" for="ats-temp-file">选择本次检测的 PDF 或 .docx 文件：</label>
            <input
              id="ats-temp-file"
              type="file"
              accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
              class="mt-2 block w-full text-sm text-slate-600"
              data-testid="ats-temp-file-input"
              @change="onTempFileChange"
            />
            <p class="mt-2 text-xs text-slate-500" data-testid="ats-temp-privacy-note">
              仅本次读取、不保存：临时文件只在本机内存中解析一次，不会持久化到本地数据，也不会发送到任何外部服务。
            </p>
            <p v-if="tempFile" class="mt-1 text-xs text-slate-600" data-testid="ats-temp-file-name">
              已选择：{{ tempFile.name }}
            </p>
          </div>
          <p class="mt-2 text-xs text-slate-500">没有可检测版式来源时，字体与布局、图片、表格、文本框等版式项标记为「无法检测」，只给出修正说明，不提供结构化写回。</p>
        </div>
        <el-button type="primary" data-testid="start-ats-check" :disabled="!canDetect || busy" :loading="busy" @click="runCheck">开始 ATS 检测</el-button>
      </div>
      <p v-if="detectHint" class="mt-3 text-sm text-slate-500">{{ detectHint }}</p>
      <p v-if="records.length" class="mt-4 text-sm text-slate-500">已有 {{ records.length }} 条独立 ATS 检测记录；重复检测保留多条历史，可单独导出 PDF 或删除。</p>
    </section>

    <section v-if="selected" aria-label="检测结果" class="space-y-6">
      <article class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 class="text-lg font-semibold text-slate-900">检测结果</h2>
            <p class="mt-1 text-xs text-slate-500">
              检测时间：{{ selected.created_at.slice(0, 19).replace('T', ' ') }}
              <span v-if="selected.resume_name"> · 版本：{{ selected.resume_name }}</span>
              <span v-if="staleLabel(selected)" class="ml-2 rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800" data-testid="ats-result-stale">{{ staleLabel(selected) }}</span>
            </p>
            <p class="mt-1 text-xs text-slate-500" data-testid="ats-record-source">本次检测来源：{{ selected.source?.label || selected.analysis.source.label }}</p>
            <p
              v-if="selected.source?.mismatch_hint"
              class="mt-1 text-xs leading-5 text-amber-700"
              role="status"
              data-testid="ats-mismatch-hint"
            >
              {{ selected.source.mismatch_hint }}
            </p>
          </div>
        </div>
        <p class="mt-4 text-2xl font-semibold text-teal-800" data-testid="ats-composite">
          总分：{{ selected.analysis.composite.score === null ? '无可检测维度' : selected.analysis.composite.score }}
        </p>
        <p class="mt-1 text-sm text-slate-500">
          可检测维度 {{ selected.analysis.composite.detectable_dimensions }}/{{ selected.analysis.composite.total_dimensions }} 的算术平均；不设通过线或等级。
        </p>
        <p class="mt-1 text-sm text-slate-600" data-testid="ats-coverage">
          覆盖：可检测维度 {{ selected.analysis.coverage.dimensions_detectable }}/{{ selected.analysis.coverage.dimensions_total }}
          · 可检测项 {{ selected.analysis.coverage.items_detectable }}/{{ selected.analysis.coverage.items_total }}
        </p>

        <div class="mt-5 grid gap-4 md:grid-cols-2">
          <article
            v-for="dimension in selected.analysis.dimensions"
            :key="dimension.key"
            class="rounded-xl border border-slate-200 bg-slate-50 p-4"
            :data-testid="`ats-dimension-${dimension.key}`"
          >
            <div class="flex items-center justify-between gap-2">
              <h3 class="font-semibold text-slate-900">{{ dimension.title }}</h3>
              <span
                class="rounded-full px-2 py-0.5 text-xs font-medium"
                :class="dimension.status === 'detectable' ? 'bg-teal-100 text-teal-800' : 'bg-amber-100 text-amber-800'"
              >{{ dimension.status === 'detectable' ? '可检测' : '无法检测' }}</span>
            </div>
            <p v-if="dimension.score === null" class="mt-2 font-medium text-amber-800">无法检测</p>
            <p v-else class="mt-2 text-2xl font-semibold text-teal-800">{{ dimension.score }} 分</p>
            <p class="mt-1 text-xs text-slate-500">可检测项 {{ dimension.coverage.detectable }}/{{ dimension.coverage.total }}</p>
            <ul class="mt-3 space-y-3">
              <li
                v-for="item in dimension.items"
                :key="item.key"
                class="border-t border-slate-200 pt-3"
                :data-testid="`ats-item-${dimension.key}-${item.key}`"
              >
                <p class="text-sm font-medium text-slate-800">
                  {{ item.title }}
                  <span v-if="item.score === null" class="ml-1 text-amber-700">无法检测</span>
                  <span v-else class="ml-1" :class="item.score >= 100 ? 'text-teal-700' : 'text-rose-700'">{{ item.score }} 分</span>
                </p>
                <ul class="mt-1 list-disc space-y-0.5 pl-4 text-xs leading-5 text-slate-600">
                  <li v-for="(line, index) in item.evidence" :key="index">{{ line }}</li>
                </ul>
                <p v-if="item.guidance" class="mt-1 text-xs leading-5 text-slate-500">修正说明：{{ item.guidance }}</p>
              </li>
            </ul>
          </article>
        </div>
      </article>

      <article class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 class="text-lg font-semibold text-slate-900">文本整改建议</h2>
        <p class="mt-1 text-sm text-slate-500">由本地规则生成，可逐条接受、拒绝或编辑；只有接受或编辑写入时才生成修改历史。图片、表格、字体等纯版式问题只给修正说明，不提供结构化写回。</p>
        <p v-if="!selected.remediations.length" class="mt-4 text-sm text-slate-500">没有可写回的文本整改建议。</p>
        <ul v-else class="mt-4 space-y-3" aria-label="文本整改建议列表">
          <li
            v-for="remediation in selected.remediations"
            :key="remediation.id"
            class="rounded-xl border border-slate-200 p-4"
            :data-testid="remediationTestId(remediation)"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0">
                <p class="text-sm font-semibold text-slate-900">{{ remediation.location }} · {{ remediation.title }}</p>
                <p class="mt-1 text-sm text-slate-600"><span class="text-slate-400">原始文本：</span>{{ remediation.original_text }}</p>
                <p class="mt-1 text-sm text-slate-700"><span class="text-slate-400">建议：</span>{{ remediation.proposed_text }}</p>
                <p v-if="remediation.conflict?.blocked" class="mt-2 text-xs text-rose-700" data-testid="ats-remediation-conflict">
                  {{ remediation.conflict.reason }}
                </p>
              </div>
              <div class="flex shrink-0 flex-col items-end gap-2">
                <span
                  class="rounded-full px-2 py-0.5 text-xs font-medium"
                  :class="{
                    'bg-slate-100 text-slate-600': remediation.state === 'pending',
                    'bg-teal-100 text-teal-800': remediation.state === 'accepted',
                    'bg-rose-100 text-rose-800': remediation.state === 'rejected',
                    'bg-sky-100 text-sky-800': remediation.state === 'edited',
                  }"
                  :data-testid="`ats-state-${remediation.state}`"
                >
                  {{ { pending: '待处理', accepted: '已接受', rejected: '已拒绝', edited: '已编辑' }[remediation.state ?? 'pending'] }}
                </span>
                <div v-if="remediation.state === 'pending'" class="flex gap-2">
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
            </div>
            <div v-if="editingId === remediation.id" class="mt-3 border-t border-slate-200 pt-3">
              <label class="text-sm font-medium text-slate-700" :for="`ats-edit-${remediation.id}`">编辑后的确认内容：</label>
              <textarea
                :id="`ats-edit-${remediation.id}`"
                v-model="editText"
                rows="3"
                class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                :data-testid="`${remediationTestId(remediation)}-edit-text`"
              ></textarea>
              <div class="mt-2 flex gap-2">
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
      </article>
    </section>

    <section class="mt-10 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 class="text-lg font-semibold text-slate-900">ATS 检测记录</h2>
      <p v-if="!records.length" class="mt-4 text-sm text-slate-500">尚无 ATS 检测记录；发起一次检测后会在这里按时间倒序保留多条历史。</p>
      <ul v-else class="mt-4 space-y-3" aria-label="ATS 检测记录列表">
        <li
          v-for="record in records"
          :key="record.id"
          class="rounded-xl border border-slate-200 p-4"
          data-testid="ats-record-item"
        >
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p class="text-xs font-medium text-slate-500">
                {{ record.created_at.slice(0, 19).replace('T', ' ') }}
                <span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span>
              </p>
              <p class="mt-1 text-sm text-slate-700">
                总分：{{ record.analysis.composite.score === null ? '无可检测维度' : record.analysis.composite.score }}
                · 可检测项 {{ record.analysis.coverage.items_detectable }}/{{ record.analysis.coverage.items_total }}
                · 来源：{{ sourceKindLabel(record.source_kind) }}<template v-if="record.source_name">（{{ record.source_name }}）</template>
              </p>
              <p class="mt-1 text-xs text-slate-500" data-testid="ats-record-source-label">{{ record.source?.label || record.analysis.source.label }}</p>
              <span
                v-if="staleLabel(record)"
                class="mt-1 inline-block rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800"
                data-testid="ats-record-stale"
              >{{ staleLabel(record) }}</span>
            </div>
            <div class="flex flex-wrap gap-2">
              <el-button size="small" :data-testid="`ats-record-view-${record.id}`" @click="selectRecord(record)">查看</el-button>
              <el-button size="small" :data-testid="`ats-record-pdf-${record.id}`" @click="exportPdf(record)">导出 PDF</el-button>
              <el-button size="small" type="danger" :data-testid="`ats-record-delete-${record.id}`" @click="pendingDelete = record">删除</el-button>
            </div>
          </div>
        </li>
      </ul>
    </section>

    <el-dialog v-model="pendingDelete" title="永久删除 ATS 检测记录" width="min(480px, 92vw)" :close-on-click-modal="false">
      <div data-testid="ats-delete-dialog">
        <p class="leading-6 text-slate-700">
          确认永久删除该 ATS 检测记录吗？删除后无法恢复，该记录的评分、依据与整改建议将一并移除。当前简历与其他记录不受影响。
        </p>
      </div>
      <template #footer>
        <el-button @click="pendingDelete = null">取消</el-button>
        <el-button type="danger" data-testid="ats-delete-confirm" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </main>
</template>
