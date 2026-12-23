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
  <div class="stack" data-testid="templates-view" data-od-id="page-templates">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / TEMPLATES</div>
      <div class="row-between">
        <h1>自定义模板</h1>
        <div class="row">
          <el-button data-testid="template-import-button" @click="pickImportFile">导入模板</el-button>
          <el-button type="primary" data-testid="template-create-button" @click="beginCreate">新建模板</el-button>
        </div>
      </div>
      <p class="page-lead">
        模板只保存优化规则、关键词偏好和表达风格，可被单个生成任务选择（一次任务最多一个）。模板不能执行脚本、访问网络或本地文件，也不影响诊断、匹配、ATS、风险检测与加密备份。
      </p>
    </header>

    <input
      ref="fileInput"
      data-testid="template-import-file"
      type="file"
      accept="application/json,.json"
      class="hidden"
      @change="onFileSelected"
    />

    <p v-if="status" role="status" class="status-bar status-ok" data-testid="template-status">{{ status }}</p>
    <p v-if="error && !dialog" role="alert" class="status-bar status-err" data-testid="template-error">
      {{ error }}
    </p>

    <section v-if="loading" class="loading">正在读取模板</section>
    <section v-else-if="templates.length === 0" class="empty" data-testid="template-empty">
      还没有自定义模板。新建或导入模板后，可在生成任务中选择应用。
    </section>
    <section v-else class="stack-sm" data-od-id="list-templates">
      <article
        v-for="template in templates"
        :key="template.id"
        data-testid="template-card"
        data-od-id="template-card"
        :aria-label="template.name"
        class="list-row"
      >
        <div class="grow">
          <div class="list-title">
            <h2 style="font-size: var(--text-base); font-weight: 600; letter-spacing: -0.01em">
              {{ template.name }}
            </h2>
            <span class="tag" data-testid="template-enabled-badge" :class="template.enabled ? 'tag-ok' : 'tag-noicon'">
              {{ template.enabled ? '已启用' : '未启用' }}
            </span>
            <span class="xs muted mono">格式版本 {{ template.format_version }}</span>
          </div>
          <dl class="kv mt-2">
            <dt>优化规则</dt>
            <dd>{{ template.optimization_rules.length ? template.optimization_rules.join('；') : '（无）' }}</dd>
            <dt>关键词</dt>
            <dd>{{ template.keyword_preferences.length ? template.keyword_preferences.join('、') : '（无）' }}</dd>
            <dt>表达风格</dt>
            <dd>{{ template.expression_style || '（无）' }}</dd>
          </dl>
        </div>
        <div class="list-actions">
          <el-button size="small" data-testid="template-toggle-button" @click="toggleEnabled(template)">
            {{ template.enabled ? '禁用' : '启用' }}
          </el-button>
          <el-button size="small" data-testid="template-export-button" @click="beginExport(template)">导出</el-button>
          <el-button size="small" data-testid="template-edit-button" @click="beginEdit(template)">编辑</el-button>
          <el-button size="small" type="danger" plain data-testid="template-delete-button" @click="beginDelete(template)">删除</el-button>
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
        <div class="field mb-4">
          <label>模板名称</label>
          <el-input v-model="form.name" data-testid="template-name-input" aria-label="模板名称" placeholder="例如：互联网简洁风" />
        </div>
        <div class="field mb-4">
          <label>优化规则（每行一条）</label>
          <el-input
            v-model="rulesText"
            data-testid="template-rules-input"
            aria-label="优化规则"
            type="textarea"
            :rows="4"
            placeholder="例如：&#10;保持要点简洁&#10;优先用动词开头"
          />
        </div>
        <div class="field mb-4">
          <label>关键词偏好（每行一个）</label>
          <el-input
            v-model="keywordsText"
            data-testid="template-keywords-input"
            aria-label="关键词偏好"
            type="textarea"
            :rows="3"
            placeholder="例如：用户增长"
          />
        </div>
        <div class="field">
          <label>表达风格</label>
          <el-input
            v-model="form.expression_style"
            data-testid="template-style-input"
            aria-label="表达风格"
            placeholder="例如：专业、简洁，避免夸张措辞"
          />
        </div>
        <p class="xs muted mt-3">
          模板是纯数据：不能包含动态字段引用、脚本、网络地址或本地文件路径，也不能要求补造事实。
        </p>
      </template>

      <template v-else-if="dialog === 'sensitive'">
        <p class="small" data-testid="template-sensitive-message">
          模板内容包含疑似敏感信息。模板可能被导出分享，请确认是否继续保存：
        </p>
        <ul class="stack-sm mt-3" data-testid="template-sensitive-list">
          <li v-for="warning in pendingWarnings" :key="warning.code" class="small" style="color: var(--danger)">
            {{ warning.message }}
          </li>
        </ul>
        <p class="xs muted mt-3">确认即表示你已知晓这些内容会随模板保存并可能进入导出文件。</p>
      </template>

      <template v-else-if="dialog === 'conflict'">
        <p class="small" data-testid="template-conflict-message">{{ conflictMessage }}</p>
        <div class="panel-inner mt-3 stack-sm" data-testid="template-conflict-diff">
          <div v-for="entry in diffEntries(conflictDiff ?? {})" :key="entry.field">
            <p class="field-label">{{ entry.field }}</p>
            <p class="small">现有：{{ entry.oldValue }}</p>
            <p class="small">导入：{{ entry.newValue }}</p>
          </div>
        </div>
        <div class="field mt-4">
          <label>另存为的新名称</label>
          <el-input
            v-model="newName"
            data-testid="template-new-name-input"
            aria-label="另存为的新名称"
            placeholder="输入一个不重复的名称"
          />
        </div>
      </template>

      <template v-else-if="dialog === 'export'">
        <div class="status-bar status-warn" data-testid="template-export-warning">
          导出文件是外部文件，保存到本地后可能被其他人读取；请确认内容并自行保管。导出只包含模板定义，不含简历、职业档案、任务历史、模型地址或 API Key。
        </div>
        <pre class="pre mt-3" data-testid="template-export-content">{{ exportPreview?.content }}</pre>
      </template>

      <template v-else-if="dialog === 'delete'">
        <p class="small">确认永久删除模板“{{ pendingTemplate?.name }}”吗？已保存的模板快照不受影响，但该模板本身无法在应用内恢复。</p>
      </template>

      <p v-if="error" role="alert" class="status-bar status-err mt-4" data-testid="template-dialog-error">
        {{ error }}
      </p>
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
  </div>
</template>
