<script setup lang="ts">
import { onMounted, ref } from 'vue'
import {
  IDENTITY_KIND_OPTIONS,
  createIdentityField,
  deleteIdentityField,
  listIdentityFields,
  previewIdentityRelease,
  updateIdentityField,
} from '../domain/identity-api'
import type { IdentityField, IdentityPreview } from '../domain/identity-api'

const fields = ref<IdentityField[]>([])
const loading = ref(false)
const error = ref('')
const status = ref('')
const dialog = ref<'create' | 'edit' | 'delete' | null>(null)
const editingId = ref<number | null>(null)
const pendingId = ref<number | null>(null)
const form = ref<{ kind: IdentityField['kind']; value: string; label: string }>({
  kind: 'name',
  value: '',
  label: '',
})
const pendingField = (id: number | null): IdentityField | undefined =>
  fields.value.find((field) => field.id === id)

async function refresh() {
  loading.value = true
  try {
    fields.value = await listIdentityFields()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取身份资料失败。'
  } finally {
    loading.value = false
  }
}

// 按次放行预览：默认全过滤，勾选即为本次明确放行
const allowedIds = ref<number[]>([])
const preview = ref<IdentityPreview | null>(null)
const previewError = ref('')
const previewLoading = ref(false)

async function refreshPreview() {
  if (fields.value.length === 0) {
    preview.value = null
    return
  }
  previewLoading.value = true
  previewError.value = ''
  try {
    preview.value = await previewIdentityRelease(allowedIds.value)
  } catch (cause) {
    previewError.value = cause instanceof Error ? cause.message : '生成预览失败。'
  } finally {
    previewLoading.value = false
  }
}

function toggleAllowed(id: number, checked: boolean) {
  if (checked) {
    if (!allowedIds.value.includes(id)) allowedIds.value = [...allowedIds.value, id]
  } else {
    allowedIds.value = allowedIds.value.filter((value) => value !== id)
  }
  void refreshPreview()
}

onMounted(async () => {
  await refresh()
  await refreshPreview()
})

function beginCreate() {
  form.value = { kind: 'name', value: '', label: '' }
  editingId.value = null
  dialog.value = 'create'
  error.value = ''
}

function beginEdit(field: IdentityField) {
  form.value = { kind: field.kind, value: field.value, label: field.kind === 'other' ? field.label : '' }
  editingId.value = field.id
  dialog.value = 'edit'
  error.value = ''
}

async function save() {
  error.value = ''
  if (!form.value.value.trim()) {
    error.value = '请填写身份资料内容。'
    return
  }
  if (form.value.kind === 'other' && !form.value.label.trim()) {
    error.value = '「其他」类别需要填写名称。'
    return
  }
  try {
    if (editingId.value === null) {
      await createIdentityField({
        kind: form.value.kind,
        value: form.value.value.trim(),
        ...(form.value.kind === 'other' ? { label: form.value.label.trim() } : {}),
      })
      status.value = '身份资料已添加。'
    } else {
      const payload: { value: string; label?: string } = { value: form.value.value.trim() }
      if (form.value.kind === 'other') payload.label = form.value.label.trim()
      await updateIdentityField(editingId.value, payload)
      status.value = '身份资料已更新。'
    }
    dialog.value = null
    await refresh()
    await refreshPreview()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '身份资料保存失败。'
  }
}

function beginDelete(field: IdentityField) {
  pendingId.value = field.id
  dialog.value = 'delete'
  error.value = ''
}

async function confirmDelete() {
  if (pendingId.value === null) return
  const field = pendingField(pendingId.value)
  try {
    await deleteIdentityField(pendingId.value)
    dialog.value = null
    allowedIds.value = allowedIds.value.filter((id) => id !== pendingId.value)
    status.value = `已删除身份资料「${field?.label ?? ''}」。旧记录仍保留下次使用时的字段快照。`
    await refresh()
    await refreshPreview()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '删除身份资料失败。'
  }
}

function statusOf(id: number): 'released' | 'filtered' | null {
  const item = preview.value?.fields.find((entry) => entry.id === id)
  if (!item) return null
  if (item.released) return 'released'
  if (item.filtered) return 'filtered'
  return null
}
</script>

<template>
  <main class="mx-auto min-h-screen max-w-5xl px-5 py-12 sm:px-8">
    <header class="mb-8 flex flex-wrap items-end justify-between gap-4 border-b border-slate-200 pb-6">
      <div>
        <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
        <h1 class="text-3xl font-semibold tracking-tight text-slate-900">身份资料</h1>
        <p class="mt-2 max-w-3xl text-slate-600">
          姓名、电话、邮箱、住址等直接身份信息只由你手动添加、编辑和删除；系统不会从简历、职业档案或导入文件自动提取。
          身份资料不提供历史版本——每次生成只保存当次选中字段的快照。直接身份信息默认从模型请求中过滤，可按字段逐次放行。
        </p>
      </div>
      <el-button type="primary" data-testid="identity-create-button" @click="beginCreate">添加身份资料</el-button>
    </header>

    <p
      v-if="status"
      role="status"
      data-testid="identity-status"
      class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900"
    >
      {{ status }}
    </p>
    <p
      v-if="error && !dialog"
      role="alert"
      data-testid="identity-error"
      class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900"
    >
      {{ error }}
    </p>

    <section v-if="loading" class="py-12 text-center text-slate-500">正在读取身份资料…</section>
    <section
      v-else-if="fields.length === 0"
      data-testid="identity-empty"
      class="rounded-2xl border border-dashed border-slate-300 px-6 py-14 text-center text-slate-600"
    >
      还没有身份资料。手动添加的字段才会保存；系统不会从简历或导入文件自动提取联系方式。
    </section>
    <section v-else class="space-y-4" data-testid="identity-list">
      <article
        v-for="field in fields"
        :key="field.id"
        :aria-label="field.label"
        :data-testid="`identity-field-item-${field.id}`"
        class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
      >
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <h2 class="text-lg font-semibold text-slate-900">{{ field.label }}</h2>
              <el-tag v-if="statusOf(field.id) === 'released'" type="success" size="small" data-testid="identity-status-released">
                本次放行
              </el-tag>
              <el-tag v-else-if="statusOf(field.id) === 'filtered'" type="info" size="small" data-testid="identity-status-filtered">
                默认过滤
              </el-tag>
            </div>
            <p class="mt-2 break-all text-sm text-slate-600" :data-testid="`identity-field-value-${field.id}`">
              {{ field.value }}
            </p>
          </div>
          <div class="flex flex-wrap gap-2">
            <el-button size="small" :data-testid="`identity-edit-button-${field.id}`" @click="beginEdit(field)">编辑</el-button>
            <el-button
              size="small"
              type="danger"
              plain
              :data-testid="`identity-delete-button-${field.id}`"
              @click="beginDelete(field)"
            >
              删除
            </el-button>
          </div>
        </div>
      </article>
    </section>

    <section
      v-if="fields.length > 0"
      class="mt-10 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      data-testid="identity-preview-panel"
    >
      <h2 class="text-xl font-semibold text-slate-900">外发过滤预览</h2>
      <p class="mt-2 text-sm text-slate-600">
        直接身份信息默认过滤。勾选的字段才按本次请求放行；未勾选的字段不会进入模型请求，也不会进入输入快照。
      </p>
      <div class="mt-4 space-y-3">
        <div
          v-for="field in fields"
          :key="field.id"
          class="flex items-center gap-3"
          :data-testid="`identity-allow-row-${field.id}`"
        >
          <el-checkbox
            :model-value="allowedIds.includes(field.id)"
            :data-testid="`identity-allow-${field.id}`"
            @change="toggleAllowed(field.id, $event as boolean)"
          >
            本次放行「{{ field.label }}」
          </el-checkbox>
        </div>
      </div>
      <p v-if="previewError" role="alert" class="mt-4 rounded-lg bg-rose-50 p-3 text-sm text-rose-800">
        {{ previewError }}
      </p>
      <div v-if="preview" class="mt-5 rounded-xl border border-slate-200 bg-slate-50 p-4">
        <div class="flex flex-wrap gap-2">
          <el-tag
            v-for="id in preview.released"
            :key="`released-${id}`"
            type="success"
            size="small"
            :data-testid="`identity-preview-released-${id}`"
          >
            放行：{{ pendingField(id)?.label ?? id }}
          </el-tag>
          <el-tag
            v-for="id in preview.filtered"
            :key="`filtered-${id}`"
            type="info"
            size="small"
            :data-testid="`identity-preview-filtered-${id}`"
          >
            过滤：{{ pendingField(id)?.label ?? id }}
          </el-tag>
          <span v-if="preview.released.length === 0 && preview.filtered.length === 0" class="text-sm text-slate-500">
            暂无可展示字段
          </span>
        </div>
        <p class="mt-3 break-all text-sm leading-6 text-slate-700" data-testid="identity-preview-text">
          {{ preview.text }}
        </p>
        <p v-if="previewLoading" class="mt-2 text-xs text-slate-500">正在计算预览…</p>
      </div>
    </section>

    <el-dialog
      v-model="dialog"
      :title="dialog === 'delete' ? '删除身份资料' : editingId === null ? '添加身份资料' : '编辑身份资料'"
      width="min(520px, 92vw)"
      :close-on-click-modal="false"
    >
      <template v-if="dialog === 'create' || dialog === 'edit'">
        <label class="mb-1 block text-sm font-medium">类别</label>
        <el-select
          v-model="form.kind"
          aria-label="身份资料类别"
          class="mb-4 w-full"
          data-testid="identity-kind-select"
          :disabled="dialog === 'edit'"
        >
          <el-option
            v-for="option in IDENTITY_KIND_OPTIONS"
            :key="option.value"
            :value="option.value"
            :label="option.label"
          />
        </el-select>
        <label v-if="form.kind === 'other'" class="mb-1 block text-sm font-medium">名称</label>
        <el-input
          v-if="form.kind === 'other'"
          v-model="form.label"
          aria-label="身份资料名称"
          placeholder="如：微信"
          class="mb-4"
          data-testid="identity-label-input"
        />
        <label class="mb-1 block text-sm font-medium">内容</label>
        <el-input
          v-model="form.value"
          aria-label="身份资料内容"
          data-testid="identity-value-input"
          @keyup.enter="save"
        />
        <p class="mt-3 text-xs text-slate-500">身份资料不会自动从简历提取；保存后仅手动维护。</p>
      </template>
      <template v-else-if="dialog === 'delete'">
        <p class="leading-6 text-slate-700">
          确认删除「{{ pendingField(pendingId)?.label }}」（{{ pendingField(pendingId)?.value }}）吗？已生成记录中的字段快照不受影响。
        </p>
      </template>
      <p v-if="error" role="alert" class="mt-4 rounded-lg bg-rose-50 p-3 text-sm text-rose-800">{{ error }}</p>
      <template #footer>
        <el-button @click="dialog = null">取消</el-button>
        <el-button v-if="dialog === 'create' || dialog === 'edit'" type="primary" data-testid="identity-save-button" @click="save">
          保存
        </el-button>
        <el-button v-else-if="dialog === 'delete'" type="danger" data-testid="identity-confirm-delete" @click="confirmDelete">
          确认删除
        </el-button>
      </template>
    </el-dialog>
  </main>
</template>
