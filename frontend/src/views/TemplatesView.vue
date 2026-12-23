<script setup lang="ts">
import { onMounted, ref } from 'vue'
import {
  TemplateApiError,
  createTemplate,
  deleteTemplate,
  exportTemplateFile,
  getTemplate,
  importTemplate,
  listTemplates,
  setTemplateEnabled,
  updateTemplate,
} from '../domain/templates-api'
import type { Template, TemplateDiff, TemplateInput, TemplateWarning } from '../domain/templates-api'

const templates = ref<Template[]>([])
const loading = ref(false)
const error = ref('')
const status = ref('')

// 创建 / 编辑
const dialog = ref<'form' | 'sensitive' | 'conflict' | 'export' | 'delete' | null>(null)
const editingId = ref<number | null>(null)
const form = ref<TemplateInput>({ name: '', optimization_rules: [], keyword_preferences: [], expression_style: '' })
const rulesText = ref('')
const keywordsText = ref('')
const pendingId = ref<number | null>(null)
const pendingTemplate = ref<Template | null>(null)

// 敏感内容确认
const pendingWarnings = ref<TemplateWarning[]>([])
const pendingConfirmAction = ref<(() => Promise<void>) | null>(null)

// 导入
const pendingFile = ref<File | null>(null)
const conflictDiff = ref<TemplateDiff | null>(null)
const conflictMessage = ref('')
const newName = ref('')

// 导出预览
const exportPreview = ref<{ id: number; name: string; content: string } | null>(null)

const fileInput = ref<HTMLInputElement | null>(null)

function lines(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

async function refresh() {
  loading.value = true
  try {
    templates.value = await listTemplates()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取模板失败。'
  } finally {
    loading.value = false
  }
}

onMounted(refresh)

function beginCreate() {
  editingId.value = null
  form.value = { name: '', optimization_rules: [], keyword_preferences: [], expression_style: '' }
  rulesText.value = ''
  keywordsText.value = ''
  error.value = ''
  dialog.value = 'form'
}

function beginEdit(template: Template) {
  editingId.value = template.id
  form.value = {
    name: template.name,
    optimization_rules: template.optimization_rules,
    keyword_preferences: template.keyword_preferences,
    expression_style: template.expression_style,
  }
  rulesText.value = template.optimization_rules.join('\n')
  keywordsText.value = template.keyword_preferences.join('\n')
  error.value = ''
  dialog.value = 'form'
}

async function handleApiError(cause: unknown, fallback: string): Promise<boolean> {
  if (cause instanceof TemplateApiError && cause.code === 'sensitive_content_unconfirmed') {
    pendingWarnings.value = cause.warnings
    return true // 由调用方决定确认动作
  }
  error.value = cause instanceof Error ? cause.message : fallback
  return false
}

async function submitForm(confirmSensitive = false) {
  error.value = ''
  const payload: TemplateInput = {
    name: form.value.name,
    optimization_rules: lines(rulesText.value),
    keyword_preferences: lines(keywordsText.value),
    expression_style: form.value.expression_style,
    confirm_sensitive: confirmSensitive,
  }
  try {
    if (editingId.value === null) await createTemplate(payload)
    else await updateTemplate(editingId.value, payload)
    dialog.value = null
    status.value = editingId.value === null ? '模板已保存。' : '模板已更新。'
    await refresh()
  } catch (cause) {
    if (await handleApiError(cause, '模板保存失败。')) {
      pendingConfirmAction.value = () => submitForm(true)
      dialog.value = 'sensitive'
      return
    }
  }
}

function confirmSensitive() {
  const action = pendingConfirmAction.value
  pendingConfirmAction.value = null
  pendingWarnings.value = []
  // 由确认动作自己决定成功后关哪个对话框（表单留在原处由 submitForm 关闭）
  void action?.()
}

function cancelSensitive() {
  pendingConfirmAction.value = null
  pendingWarnings.value = []
  if (pendingFile.value !== null) {
    pendingFile.value = null // 取消导入的敏感确认：放弃本次导入
    dialog.value = null
    return
  }
  dialog.value = 'form'
}

function pickImportFile() {
  fileInput.value?.click()
}

async function onFileSelected(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  pendingFile.value = file
  error.value = ''
  await runImport({})
}

async function runImport(options: {
  mode?: '' | 'save_as' | 'replace'
  newName?: string
  confirmSensitive?: boolean
  confirmReplace?: boolean
}) {
  if (!pendingFile.value) return
  error.value = ''
  try {
    await importTemplate(pendingFile.value, options)
    pendingFile.value = null
    conflictDiff.value = null
    dialog.value = null
    status.value = '模板已导入，默认未启用；可在列表中启用后再用于任务。'
    await refresh()
  } catch (cause) {
    if (cause instanceof TemplateApiError && cause.code === 'sensitive_content_unconfirmed') {
      pendingWarnings.value = cause.warnings
      pendingConfirmAction.value = () => runImport({ ...options, confirmSensitive: true })
      dialog.value = 'sensitive'
      return
    }
    if (cause instanceof TemplateApiError && cause.status === 409 && cause.diff) {
      conflictDiff.value = cause.diff
      conflictMessage.value = cause.message
      const existing = templates.value.find((item) => item.id === cause.existingId)
      newName.value = existing ? `${existing.name}（导入）` : ''
      dialog.value = 'conflict'
      return
    }
    pendingFile.value = null
    dialog.value = null
    error.value = cause instanceof Error ? cause.message : '模板导入失败。'
  }
}

function diffEntries(diff: TemplateDiff): { field: string; oldValue: string; newValue: string }[] {
  const label: Record<string, string> = {
    name: '名称',
    optimization_rules: '优化规则',
    keyword_preferences: '关键词偏好',
    expression_style: '表达风格',
    format_version: '格式版本',
  }
  const render = (value: unknown): string =>
    Array.isArray(value) ? value.join('、') : value === undefined || value === null ? '（无）' : String(value)
  return Object.entries(diff).map(([field, change]) => ({
    field: label[field] ?? field,
    oldValue: render(change.old),
    newValue: render(change.new),
  }))
}

async function confirmSaveAs() {
  const name = newName.value.trim()
  if (!name) {
    error.value = '请填写另存为的新模板名称。'
    return
  }
  await runImport({ mode: 'save_as', newName: name })
}

async function confirmReplace() {
  await runImport({ mode: 'replace', confirmReplace: true })
}

async function toggleEnabled(template: Template) {
  error.value = ''
  try {
    await setTemplateEnabled(template.id, !template.enabled)
    status.value = template.enabled ? `模板“${template.name}”已禁用。` : `模板“${template.name}”已启用。`
    await refresh()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '启用状态更新失败。'
  }
}

async function beginExport(template: Template) {
  error.value = ''
  try {
    const fresh = await getTemplate(template.id)
    exportPreview.value = {
      id: fresh.id,
      name: fresh.name,
      content: JSON.stringify(
        {
          format: 'offresume-template',
          format_version: fresh.format_version,
          name: fresh.name,
          optimization_rules: fresh.optimization_rules,
          keyword_preferences: fresh.keyword_preferences,
          expression_style: fresh.expression_style,
        },
        null,
        2,
      ),
    }
    dialog.value = 'export'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取导出预览失败。'
  }
}

async function confirmExport() {
  if (!exportPreview.value) return
  error.value = ''
  try {
    const { blob, filename } = await exportTemplateFile(exportPreview.value.id)
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
    dialog.value = null
    status.value = '模板定义已导出为 JSON 文件；该文件是外部文件，请自行保管。'
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '模板导出失败。'
  }
}

function beginDelete(template: Template) {
  pendingTemplate.value = template
  pendingId.value = template.id
  error.value = ''
  dialog.value = 'delete'
}

async function confirmDelete() {
  if (pendingId.value === null) return
  try {
    await deleteTemplate(pendingId.value)
    dialog.value = null
    status.value = `已删除模板“${pendingTemplate.value?.name ?? ''}”。`
    pendingTemplate.value = null
    await refresh()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '删除模板失败。'
  }
}
</script>

<template>
  <main data-testid="templates-view" class="mx-auto min-h-screen max-w-5xl px-5 py-12 sm:px-8">
    <header class="mb-8 flex flex-wrap items-end justify-between gap-4 border-b border-slate-200 pb-6">
      <div>
        <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
        <h1 class="text-3xl font-semibold tracking-tight text-slate-900">自定义模板</h1>
        <p class="mt-2 max-w-3xl text-slate-600">
          模板只保存优化规则、关键词偏好和表达风格，可被单个生成任务选择（一次任务最多一个）。模板不能执行脚本、访问网络或本地文件，也不影响诊断、匹配、ATS、风险检测与加密备份。
        </p>
      </div>
      <div class="flex gap-2">
        <el-button data-testid="template-import-button" @click="pickImportFile">导入模板</el-button>
        <el-button type="primary" data-testid="template-create-button" @click="beginCreate">新建模板</el-button>
      </div>
    </header>

    <input
      ref="fileInput"
      data-testid="template-import-file"
      type="file"
      accept="application/json,.json"
      class="hidden"
      @change="onFileSelected"
    />

    <p v-if="status" role="status" data-testid="template-status" class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
      {{ status }}
    </p>
    <p v-if="error && !dialog" role="alert" data-testid="template-error" class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900">
      {{ error }}
    </p>

    <section v-if="loading" class="py-12 text-center text-slate-500">正在读取模板…</section>
    <section v-else-if="templates.length === 0" data-testid="template-empty" class="rounded-2xl border border-dashed border-slate-300 px-6 py-14 text-center text-slate-600">
      还没有自定义模板。新建或导入模板后，可在生成任务中选择应用。
    </section>
    <section v-else class="space-y-4">
      <article
        v-for="template in templates"
        :key="template.id"
        data-testid="template-card"
        :aria-label="template.name"
        class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
      >
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <h2 class="text-lg font-semibold text-slate-900">{{ template.name }}</h2>
              <span
                data-testid="template-enabled-badge"
                class="rounded-full px-3 py-1 text-xs font-medium"
                :class="template.enabled ? 'bg-teal-50 text-teal-800' : 'bg-slate-100 text-slate-600'"
              >
                {{ template.enabled ? '已启用' : '未启用' }}
              </span>
              <span class="rounded-full bg-slate-50 px-3 py-1 text-xs text-slate-500">格式版本 {{ template.format_version }}</span>
            </div>
            <p class="mt-2 text-sm text-slate-600">
              优化规则：{{ template.optimization_rules.length ? template.optimization_rules.join('；') : '（无）' }}
            </p>
            <p class="mt-1 text-sm text-slate-600">
              关键词：{{ template.keyword_preferences.length ? template.keyword_preferences.join('、') : '（无）' }}
            </p>
            <p class="mt-1 text-sm text-slate-600">表达风格：{{ template.expression_style || '（无）' }}</p>
          </div>
          <div class="flex flex-wrap gap-2">
            <el-button size="small" data-testid="template-toggle-button" @click="toggleEnabled(template)">
              {{ template.enabled ? '禁用' : '启用' }}
            </el-button>
            <el-button size="small" data-testid="template-export-button" @click="beginExport(template)">导出</el-button>
            <el-button size="small" data-testid="template-edit-button" @click="beginEdit(template)">编辑</el-button>
            <el-button size="small" type="danger" plain data-testid="template-delete-button" @click="beginDelete(template)">删除</el-button>
          </div>
        </div>
      </article>
    </section>

    <el-dialog
      v-model="dialog"
      :title="dialog === 'form' ? (editingId === null ? '新建模板' : '编辑模板') : dialog === 'sensitive' ? '疑似敏感内容' : dialog === 'conflict' ? '同名模板' : dialog === 'export' ? '导出预览' : '删除模板'"
      width="min(640px, 92vw)"
      :close-on-click-modal="false"
    >
      <template v-if="dialog === 'form'">
        <label class="mb-1 block text-sm font-medium">模板名称</label>
        <el-input v-model="form.name" data-testid="template-name-input" aria-label="模板名称" class="mb-4" placeholder="例如：互联网简洁风" />
        <label class="mb-1 block text-sm font-medium">优化规则（每行一条）</label>
        <el-input
          v-model="rulesText"
          data-testid="template-rules-input"
          aria-label="优化规则"
          type="textarea"
          :rows="4"
          class="mb-4"
          placeholder="例如：&#10;保持要点简洁&#10;优先用动词开头"
        />
        <label class="mb-1 block text-sm font-medium">关键词偏好（每行一个）</label>
        <el-input
          v-model="keywordsText"
          data-testid="template-keywords-input"
          aria-label="关键词偏好"
          type="textarea"
          :rows="3"
          class="mb-4"
          placeholder="例如：用户增长"
        />
        <label class="mb-1 block text-sm font-medium">表达风格</label>
        <el-input
          v-model="form.expression_style"
          data-testid="template-style-input"
          aria-label="表达风格"
          class="mb-2"
          placeholder="例如：专业、简洁，避免夸张措辞"
        />
        <p class="text-xs text-slate-500">模板是纯数据：不能包含动态字段引用、脚本、网络地址或本地文件路径，也不能要求补造事实。</p>
      </template>

      <template v-else-if="dialog === 'sensitive'">
        <p data-testid="template-sensitive-message" class="leading-6 text-slate-700">模板内容包含疑似敏感信息。模板可能被导出分享，请确认是否继续保存：</p>
        <ul data-testid="template-sensitive-list" class="mt-3 list-disc space-y-2 pl-6 text-sm text-rose-800">
          <li v-for="warning in pendingWarnings" :key="warning.code">{{ warning.message }}</li>
        </ul>
        <p class="mt-3 text-xs text-slate-500">确认即表示你已知晓这些内容会随模板保存并可能进入导出文件。</p>
      </template>

      <template v-else-if="dialog === 'conflict'">
        <p data-testid="template-conflict-message" class="leading-6 text-slate-700">{{ conflictMessage }}</p>
        <div data-testid="template-conflict-diff" class="mt-3 space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm">
          <div v-for="entry in diffEntries(conflictDiff ?? {})" :key="entry.field">
            <p class="font-medium text-amber-900">{{ entry.field }}</p>
            <p class="text-slate-700">现有：{{ entry.oldValue }}</p>
            <p class="text-slate-700">导入：{{ entry.newValue }}</p>
          </div>
        </div>
        <label class="mb-1 mt-4 block text-sm font-medium">另存为的新名称</label>
        <el-input v-model="newName" data-testid="template-new-name-input" aria-label="另存为的新名称" placeholder="输入一个不重复的名称" />
      </template>

      <template v-else-if="dialog === 'export'">
        <p data-testid="template-export-warning" class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          导出文件是外部文件，保存到本地后可能被其他人读取；请确认内容并自行保管。导出只包含模板定义，不含简历、职业档案、任务历史、模型地址或 API Key。
        </p>
        <pre data-testid="template-export-content" class="mt-3 max-h-72 overflow-auto rounded-xl bg-slate-50 p-4 text-xs text-slate-700">{{ exportPreview?.content }}</pre>
      </template>

      <template v-else-if="dialog === 'delete'">
        <p class="leading-6 text-slate-700">
          确认永久删除模板“{{ pendingTemplate?.name }}”吗？已保存的模板快照不受影响，但该模板本身无法在应用内恢复。
        </p>
      </template>

      <p v-if="error" role="alert" data-testid="template-dialog-error" class="mt-4 rounded-lg bg-rose-50 p-3 text-sm text-rose-800">{{ error }}</p>
      <template #footer>
        <template v-if="dialog === 'form'">
          <el-button @click="dialog = null">取消</el-button>
          <el-button type="primary" data-testid="template-save-button" @click="submitForm()">保存模板</el-button>
        </template>
        <template v-else-if="dialog === 'sensitive'">
          <el-button data-testid="template-sensitive-cancel" @click="cancelSensitive">取消</el-button>
          <el-button type="warning" data-testid="template-sensitive-confirm" @click="confirmSensitive">我已知晓，继续保存</el-button>
        </template>
        <template v-else-if="dialog === 'conflict'">
          <el-button @click="dialog = null">取消</el-button>
          <el-button type="primary" data-testid="template-save-as-button" @click="confirmSaveAs">另存为</el-button>
          <el-button type="warning" data-testid="template-replace-button" @click="confirmReplace">确认替换</el-button>
        </template>
        <template v-else-if="dialog === 'export'">
          <el-button @click="dialog = null">取消</el-button>
          <el-button type="primary" data-testid="template-export-confirm" @click="confirmExport">导出 JSON 文件</el-button>
        </template>
        <template v-else-if="dialog === 'delete'">
          <el-button @click="dialog = null">取消</el-button>
          <el-button type="danger" data-testid="template-delete-confirm" @click="confirmDelete">确认删除</el-button>
        </template>
      </template>
    </el-dialog>
  </main>
</template>
