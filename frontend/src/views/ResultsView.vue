<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { getCurrentResumeForExport, getDiagnosisRecord, getOptimizationRecord, listResults, deleteOptimizationRecord, deleteDiagnosisRecord } from '../domain/results-api'
import type { CurrentResumeSource, DiagnosisResult, OptimizationResult, ResultRecord } from '../domain/results-api'
import { fetchResumeDocument, fetchOptimizationReport } from '../domain/export-api'
import { listRunningTasks } from '../domain/resume-versions-api'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { useSuggestionsStore } from '../stores/suggestions'
import SuggestionReviewDialog from '../components/SuggestionReviewDialog.vue'

const versionsStore = useResumeVersionsStore()
const suggestionsStore = useSuggestionsStore()
const showSuggestionReview = ref(false)

/** 全文诊断记录只读：详情走诊断接口，且不作为复制、导出或报告来源。 */
function isDiagnosisRecord(record: ResultRecord | null | undefined): record is DiagnosisResult {
  return record?.type === 'resume_diagnosis'
}

const records = ref<ResultRecord[]>([])
const loading = ref(false)
const error = ref('')
const selected = ref<ResultRecord | null>(null)
const currentResume = ref<CurrentResumeSource | null>(null)
const currentVersionName = ref('')
const runningCount = ref(0)
const sourceKind = ref<'current' | 'full_optimization' | 'single_optimization'>('current')
const sourceId = ref('')
const exportFormat = ref<'markdown' | 'text' | 'pdf' | 'docx'>('markdown')
// 单条优化记录导出固定纯文本/Markdown：不提供 PDF/Word，避免被误认为完整简历
const singleExportFormat = ref<'markdown' | 'text'>('markdown')
const formatOptions = computed(() => (
  sourceKind.value === 'single_optimization'
    ? [{ value: 'markdown', label: 'Markdown' }, { value: 'text', label: '纯文本' }]
    : [
        { value: 'markdown', label: 'Markdown' },
        { value: 'text', label: '纯文本' },
        { value: 'pdf', label: 'PDF' },
        { value: 'docx', label: 'Word (.docx)' },
      ]
))
watch(sourceKind, (kind) => {
  if (kind === 'single_optimization' && (exportFormat.value === 'pdf' || exportFormat.value === 'docx')) {
    exportFormat.value = 'markdown'
  }
})
const sourceLabel = computed(() => sourceKind.value === 'current' ? '当前结构化简历' : records.value.find((record) => record.id === sourceId.value)?.title ?? '未选择来源')
const exportVersionName = computed(() => {
  if (sourceKind.value === 'current') return currentVersionName.value
  return records.value.find((record) => record.id === sourceId.value)?.resume_name || currentVersionName.value
})
const currentSourceUnavailable = computed(() => !currentResume.value || currentResume.value.isStale === true || currentResume.value.parseStatus !== 'parsed')
const sourceContent = computed(() => {
  if (sourceKind.value === 'current') return currentSourceUnavailable.value || !currentResume.value ? '' : renderFullResume(currentResume.value.sections, currentResume.value.unrecognizedSegments)
  const record = records.value.find((item) => item.id === sourceId.value)
  if (!record || isDiagnosisRecord(record)) return ''
  return record.output
})
const eligibleFullSources = computed(() => records.value.filter((record): record is OptimizationResult => record.type === 'full_resume_polish'))
// 工单 13：完整优化报告的可选诊断仅限当前版本的诊断记录（列表已按选中版本过滤）
const diagnosisRecords = computed(() => records.value.filter(isDiagnosisRecord))
// 报告选择状态：来源必选全文优化记录，诊断可选（空 = 不附带）
const reportSourceId = ref('')
const reportDiagnosisId = ref('')
const priorityLabels = { high: '高', medium: '中', low: '低' } as const

function renderFullResume(sections: CurrentResumeSource['sections'], unrecognizedSegments: string[]) {
  const lines: string[] = []
  for (const section of sections) {
    if (!section.entries.length) continue
    lines.push(`## ${section.title}`, section.entries.join('\n\n'), '')
  }
  for (const fragment of unrecognizedSegments) lines.push('## 未识别内容', fragment, '')
  return lines.join('\n').trim()
}

function renderOptimizationInput(record: OptimizationResult) {
  const snapshot = record.input_snapshot as { sections?: Array<{ title?: string; entries?: string[] }>; unrecognized_segments?: string[]; entry_text?: string }
  if (record.type === 'entry_optimization') return snapshot.entry_text ?? ''
  return renderFullResume((snapshot.sections ?? []).map((section, index) => ({ type: '', title: section.title ?? `模块 ${index + 1}`, order: index, entries: section.entries ?? [] })), snapshot.unrecognized_segments ?? [])
}

function displayTime(value: string) {
  const time = new Date(value)
  return Number.isNaN(time.getTime()) || value.startsWith('legacy-') ? '历史时间不可用' : new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(time)
}

function typeLabel(record: ResultRecord) {
  return isDiagnosisRecord(record) ? '全文诊断' : record.type === 'full_resume_polish' ? '全文润色' : '单条经历优化'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [resultRecords, resume] = await Promise.all([listResults(), getCurrentResumeForExport(), versionsStore.load(), suggestionsStore.load()])
    records.value = resultRecords
    currentResume.value = resume
    // 结果按当前选中简历版本过滤；显示所属版本名称与跨版本运行数量
    currentVersionName.value = versionsStore.selected?.name ?? ''
    runningCount.value = (await listRunningTasks().catch(() => ({ tasks: [], count: 0 }))).count
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '读取结果记录失败。' }
  finally { loading.value = false }
}

onMounted(load)

async function openRecord(record: ResultRecord) {
  error.value = ''
  try {
    selected.value = isDiagnosisRecord(record) ? await getDiagnosisRecord(record.id) : await getOptimizationRecord(record.id)
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '读取结果详情失败。' }
}

const pendingDelete = ref<ResultRecord | null>(null)

function beginDelete(record: ResultRecord) {
  pendingDelete.value = record
}

async function confirmDelete() {
  if (!pendingDelete.value) return
  const record = pendingDelete.value
  try {
    if (isDiagnosisRecord(record)) await deleteDiagnosisRecord(record.id)
    else await deleteOptimizationRecord(record.id)
    records.value = records.value.filter((r) => r.id !== record.id)
    if (selected.value?.id === record.id) selected.value = null
    if (reportSourceId.value === record.id) reportSourceId.value = ''
    if (reportDiagnosisId.value === record.id) reportDiagnosisId.value = ''
    error.value = `已永久删除记录：${record.title}`
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '删除失败。' }
  finally { pendingDelete.value = null }
}

function chooseSource(event: Event) {
  const id = (event.target as HTMLSelectElement).value
  sourceId.value = id === '__current__' ? '' : id
  sourceKind.value = id === '__current__' ? 'current' : records.value.find((record) => record.id === id)?.type === 'entry_optimization' ? 'single_optimization' : 'full_optimization'
}

function triggerDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url; link.download = filename; link.click(); URL.revokeObjectURL(url)
}

function download(content: string, filename: string, type: 'text/plain' | 'text/markdown') {
  triggerDownload(new Blob([content], { type: `${type};charset=utf-8` }), filename)
}

/** 导出文件头：写明所选来源与简历版本，下载结果内也可核对。 */
function exportHeader(source: string, versionName: string) {
  return `来源：${source}\n简历版本：${versionName || '未命名版本'}\n\n`
}

async function copySource() {
  if (sourceKind.value === 'single_optimization' || currentSourceUnavailable.value || !sourceContent.value) return
  try { await navigator.clipboard.writeText(sourceContent.value); error.value = `已复制来源：${sourceLabel.value}` }
  catch { error.value = '复制失败，请检查浏览器剪贴板权限。' }
}

async function exportSource() {
  if (sourceKind.value === 'single_optimization' || currentSourceUnavailable.value || !sourceContent.value) return
  error.value = ''
  const versionName = exportVersionName.value
  const slug = sourceKind.value === 'current' ? 'current-resume' : 'full-optimization'
  try {
    if (exportFormat.value === 'pdf' || exportFormat.value === 'docx') {
      const blob = await fetchResumeDocument({
        format: exportFormat.value,
        source: sourceKind.value === 'current' ? 'current_resume' : 'full_optimization',
        record_id: sourceKind.value === 'full_optimization' ? sourceId.value : undefined,
      })
      triggerDownload(blob, `offresume-${slug}.${exportFormat.value}`)
    } else {
      const markdown = exportFormat.value === 'markdown'
      download(`${exportHeader(sourceLabel.value, versionName)}${sourceContent.value}`, `offresume-${slug}.${markdown ? 'md' : 'txt'}`, markdown ? 'text/markdown' : 'text/plain')
    }
    error.value = `已导出来源：${sourceLabel.value} · 简历版本：${versionName || '未命名版本'}`
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '导出失败，请重试。' }
}

async function copySelectedOptimization() {
  if (!selected.value || isDiagnosisRecord(selected.value)) return
  try { await navigator.clipboard.writeText(selected.value.output); error.value = `已复制来源：${selected.value.title}` }
  catch { error.value = '复制失败，请检查浏览器剪贴板权限。' }
}

function exportSelectedOptimization() {
  if (!selected.value || isDiagnosisRecord(selected.value)) return
  // 单条与详情导出仅纯文本/Markdown；PDF/Word 只经全文来源面板生成
  const markdown = singleExportFormat.value === 'markdown'
  const suffix = selected.value.type === 'entry_optimization' ? 'single-entry' : 'full-optimization'
  const versionName = selected.value.resume_name || currentVersionName.value
  download(
    `${exportHeader(selected.value.title, versionName)}${selected.value.output}`,
    `offresume-${suffix}.${markdown ? 'md' : 'txt'}`,
    markdown ? 'text/markdown' : 'text/plain',
  )
}

/** 导出完整优化报告 PDF（工单 13）：来源必选全文优化记录，诊断可选。 */
async function exportReport() {
  if (!reportSourceId.value) return
  error.value = ''
  try {
    const blob = await fetchOptimizationReport({
      record_id: reportSourceId.value,
      diagnosis_record_id: reportDiagnosisId.value || undefined,
    })
    triggerDownload(blob, 'offresume-optimization-report.pdf')
    const versionName = records.value.find((record) => record.id === reportSourceId.value)?.resume_name || currentVersionName.value
    error.value = `已导出完整优化报告 · 简历版本：${versionName || '未命名版本'}`
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '导出失败，请重试。' }
}
</script>

<template>
  <main class="mx-auto min-h-screen max-w-6xl px-5 py-12 sm:px-8">
    <header class="mb-8 border-b border-slate-200 pb-6">
      <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p><h1 class="text-3xl font-semibold tracking-tight text-slate-900">结果记录</h1><p class="mt-2 text-slate-600">优化记录和诊断记录按各自的使用边界查看；结果不自动写回当前简历。</p>
      <p class="mt-2 text-sm text-slate-700">当前选中版本：<strong data-testid="results-version-name">{{ currentVersionName || '无' }}</strong>（仅显示该版本的记录）<span v-if="runningCount > 0" class="ml-2 text-teal-700">全局运行中任务：{{ runningCount }}</span></p>
      <div class="mt-4 flex flex-wrap items-center gap-3">
        <el-button
          type="primary"
          plain
          data-testid="open-suggestion-review"
          @click="showSuggestionReview = true"
        >
          确认 AI 建议（{{ suggestionsStore.counts.pending }} 待处理）
        </el-button>
        <span class="text-xs text-slate-500">逐条接受、拒绝、编辑或合并优化建议；只有确认的内容才写入当前版本。</span>
      </div>
    </header>
    <p v-if="error" role="status" class="mb-4 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700">{{ error }}</p>
    <div class="grid gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(360px,0.9fr)]">
      <section aria-label="结果记录列表" class="space-y-3">
        <p v-if="loading" class="py-10 text-center text-slate-500">正在读取结果记录…</p>
        <p v-else-if="!records.length" class="rounded-2xl border border-dashed border-slate-300 p-8 text-center text-slate-500">暂无结果记录。</p>
        <article v-for="record in records" :key="record.id" class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
          <div class="flex flex-wrap items-center justify-between gap-3"><div><p class="text-xs font-medium text-slate-500">{{ typeLabel(record) }} · {{ displayTime(record.created_at) }}<span v-if="record.resume_name"> · 版本：{{ record.resume_name }}</span></p><h2 class="mt-1 font-semibold text-slate-900">{{ record.title }}</h2><p class="mt-1 text-sm text-slate-600">{{ record.scope }} · 原始文本版本 {{ record.raw_revision }}</p></div><div class="flex gap-2"><el-button size="small" @click="openRecord(record)">查看</el-button><el-button size="small" type="danger" plain @click="beginDelete(record)">删除</el-button></div></div>
        </article>
      </section>

      <aside class="space-y-4">
        <section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" aria-label="全文来源操作">
          <h2 class="font-semibold text-slate-900">全文比较、复制和导出</h2>
          <label for="result-source" class="mt-4 block text-sm text-slate-600">内容来源</label>
          <select id="result-source" aria-label="内容来源" class="mt-1 w-full rounded-lg border border-slate-300 p-2" :value="sourceKind === 'current' ? '__current__' : sourceId" @change="chooseSource">
            <option value="__current__">当前结构化简历</option><option v-for="record in eligibleFullSources" :key="record.id" :value="record.id">{{ record.title }}</option>
          </select>
          <p class="mt-2 text-xs text-slate-500">来源：{{ sourceLabel }}</p>
          <p class="mt-1 text-xs text-slate-500">简历版本：{{ exportVersionName || '未命名版本' }}</p>
          <p v-if="sourceKind === 'current' && currentSourceUnavailable" role="alert" class="mt-3 text-sm text-amber-800">当前简历不存在、未解析成功或已过期，不能作为复制、导出或比较来源。</p>
          <template v-else><div class="mt-4 flex flex-wrap gap-2"><el-button size="small" @click="copySource">复制全文</el-button><select v-model="exportFormat" aria-label="导出格式" class="rounded-lg border border-slate-300 px-2 text-sm"><option v-for="option in formatOptions" :key="option.value" :value="option.value">{{ option.label }}</option></select><el-button size="small" @click="exportSource">导出</el-button></div><pre class="mt-4 max-h-64 overflow-auto rounded-xl bg-slate-50 p-3 text-xs whitespace-pre-wrap">{{ sourceContent }}</pre></template>
        </section>

        <section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" aria-label="完整优化报告">
          <h2 class="font-semibold text-slate-900">导出完整优化报告</h2>
          <p class="mt-1 text-xs text-slate-500">报告绑定一条完整全文优化记录；单条经历优化不能作为报告来源。</p>
          <label for="report-source" class="mt-4 block text-sm text-slate-600">报告来源（全文优化记录）</label>
          <select
            id="report-source"
            data-testid="report-source-select"
            v-model="reportSourceId"
            class="mt-1 w-full rounded-lg border border-slate-300 p-2"
          >
            <option value="">选择全文优化记录…</option>
            <option v-for="record in eligibleFullSources" :key="record.id" :value="record.id">{{ record.title }} · {{ displayTime(record.created_at) }}</option>
          </select>
          <label for="report-diagnosis" class="mt-3 block text-sm text-slate-600">附带诊断记录（可选 · 同一版本）</label>
          <select
            id="report-diagnosis"
            data-testid="report-diagnosis-select"
            v-model="reportDiagnosisId"
            class="mt-1 w-full rounded-lg border border-slate-300 p-2"
          >
            <option value="">不附带诊断（报告将说明没有相关诊断）</option>
            <option v-for="record in diagnosisRecords" :key="record.id" :value="record.id">{{ record.title }} · {{ displayTime(record.created_at) }}</option>
          </select>
          <p class="mt-3 text-xs text-slate-500">报告含来源标识、完整优化结果、建议处理状态与实际写入修改；不含 ATS 检测、匹配记录、其他优化记录或岗位目标。</p>
          <el-button
            type="primary"
            plain
            data-testid="export-report"
            class="mt-3"
            :disabled="!reportSourceId"
            @click="exportReport"
          >
            导出报告 PDF
          </el-button>
        </section>

        <section v-if="selected" class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm" aria-label="结果详情">
          <template v-if="isDiagnosisRecord(selected)"><h2 class="text-lg font-semibold text-slate-900">{{ selected.title }}</h2><p class="mt-1 text-sm text-slate-500">诊断记录只查看，不提供复制或导出。</p><p v-if="selected.diagnosis.overall_score !== null" class="mt-4 text-lg font-semibold">综合分：{{ selected.diagnosis.overall_score }}</p><p v-else class="mt-4 font-semibold">综合分：信息不足，不计算</p><article v-for="dimension in selected.diagnosis.dimensions" :key="dimension.key" class="mt-3 rounded-xl bg-slate-50 p-3"><h3 class="font-semibold">{{ dimension.name }}：{{ dimension.score === null ? '信息不足' : dimension.score }}</h3><p class="mt-1 text-xs text-slate-600">{{ dimension.basis }}</p><ul class="mt-1 list-disc pl-5 text-sm"><li v-for="evidence in dimension.evidence" :key="evidence">{{ evidence }}</li></ul></article><article v-for="issue in selected.diagnosis.issues" :key="`${issue.location}-${issue.problem}`" class="mt-3 border-t pt-3"><p class="text-sm font-semibold">{{ issue.location }} · {{ priorityLabels[issue.priority] }}优先级</p><p class="mt-1 text-sm">{{ issue.problem }}</p><p class="mt-1 text-xs text-slate-600">{{ issue.reason }} {{ issue.suggestion }}</p></article><p class="mt-3 text-xs text-slate-500">{{ selected.diagnosis.disclaimer }}</p></template>
          <template v-else><h2 class="text-lg font-semibold text-slate-900">{{ selected.title }}</h2><p class="mt-1 text-xs text-slate-500">对比基准：该记录自身输入快照 · 原始文本版本 {{ selected.raw_revision }}</p><p class="mt-1 text-xs text-slate-500">简历版本：{{ selected.resume_name || currentVersionName || '未命名版本' }}</p><h3 class="mt-4 text-sm font-semibold">输入快照</h3><pre class="mt-1 max-h-48 overflow-auto rounded-lg bg-slate-50 p-3 text-xs whitespace-pre-wrap">{{ renderOptimizationInput(selected) }}</pre><h3 class="mt-4 text-sm font-semibold">优化结果</h3><pre class="mt-1 max-h-48 overflow-auto rounded-lg bg-slate-50 p-3 text-xs whitespace-pre-wrap">{{ selected.output }}</pre><div class="mt-3 flex flex-wrap gap-2"><el-button size="small" @click="copySelectedOptimization">复制{{ selected.type === 'entry_optimization' ? '此条结果' : '全文结果' }}</el-button><select v-model="singleExportFormat" aria-label="详情导出格式" class="rounded-lg border border-slate-300 px-2 text-sm"><option value="markdown">Markdown</option><option value="text">纯文本</option></select><el-button size="small" @click="exportSelectedOptimization">导出{{ selected.type === 'entry_optimization' ? '此条' : '全文结果' }}</el-button></div></template>
        </section>
      </aside>
    </div>

    <el-dialog v-model="pendingDelete" title="永久删除记录" width="min(480px, 92vw)" :close-on-click-modal="false">
      <p class="leading-6 text-slate-700">确认永久删除记录“{{ pendingDelete?.title }}”吗？该记录及其输入快照将被永久移除，无法在应用内恢复。当前简历和其他记录不受影响。</p>
      <template #footer>
        <el-button @click="pendingDelete = null">取消</el-button>
        <el-button type="danger" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>

    <SuggestionReviewDialog v-model="showSuggestionReview" />
  </main>
</template>
