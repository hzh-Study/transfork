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
  <div class="stack" data-od-id="page-identity">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / IDENTITY FIELDS</div>
      <h1>身份资料</h1>
      <p class="page-lead">
        姓名、电话、邮箱、住址等直接身份信息只由你手动添加、编辑和删除；系统不会从简历、职业档案或导入文件自动提取。
      </p>
      <p class="page-note">
        身份资料不提供历史版本——每次生成只保存当次选中字段的快照。直接身份信息默认从模型请求中过滤，可按字段逐次放行。
      </p>
      <div class="head-actions">
        <el-button type="primary" data-testid="identity-create-button" @click="beginCreate">添加身份资料</el-button>
      </div>
    </header>

    <p v-if="status" role="status" data-testid="identity-status" class="status-bar status-ok">
      {{ status }}
    </p>
    <p v-if="error && !dialog" role="alert" data-testid="identity-error" class="status-bar status-err">
      {{ error }}
    </p>

    <section v-if="loading" class="center small muted mt-4 mb-4">正在读取身份资料…</section>
    <section
      v-else-if="fields.length === 0"
      data-testid="identity-empty"
      class="empty"
    >
      还没有身份资料。手动添加的字段才会保存；系统不会从简历或导入文件自动提取联系方式。
    </section>
    <section v-else data-testid="identity-list">
      <article
        v-for="field in fields"
        :key="field.id"
        :aria-label="field.label"
        :data-testid="`identity-field-item-${field.id}`"
        class="list-row"
      >
        <div class="grow">
          <div class="list-title">
            <span>{{ field.label }}</span>
            <el-tag v-if="statusOf(field.id) === 'released'" type="success" size="small" data-testid="identity-status-released">
              本次放行
            </el-tag>
            <el-tag v-else-if="statusOf(field.id) === 'filtered'" type="info" size="small" data-testid="identity-status-filtered">
              默认过滤
            </el-tag>
          </div>
          <div
            class="mono mt-2"
            style="word-break: break-all"
            :data-testid="`identity-field-value-${field.id}`"
          >
            {{ field.value }}
          </div>
        </div>
        <div class="list-actions">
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
      </article>
    </section>

    <section
      v-if="fields.length > 0"
      class="panel"
      data-testid="identity-preview-panel"
    >
      <div class="panel-head"><h2>外发过滤预览</h2></div>
      <div class="panel-body stack-sm">
        <p class="small dim">
          直接身份信息默认过滤。勾选的字段才按本次请求放行；未勾选的字段不会进入模型请求，也不会进入输入快照。
        </p>
        <div class="grid-2">
          <div class="stack-sm">
            <div
              v-for="field in fields"
              :key="field.id"
              class="row"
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
          <div class="panel-inner">
            <p v-if="previewError" role="alert" class="status-bar status-err">
              {{ previewError }}
            </p>
            <template v-if="preview">
              <div class="row mb-2">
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
                <span v-if="preview.released.length === 0 && preview.filtered.length === 0" class="small muted">
                  暂无可展示字段
                </span>
              </div>
              <p
                class="small dim"
                style="word-break: break-all"
                data-testid="identity-preview-text"
              >
                {{ preview.text }}
              </p>
              <p v-if="previewLoading" class="xs muted">正在计算预览…</p>
            </template>
          </div>
        </div>
      </div>
    </section>

    <el-dialog
      v-model="dialog"
      :title="dialog === 'delete' ? '删除身份资料' : editingId === null ? '添加身份资料' : '编辑身份资料'"
      width="min(520px, 92vw)"
      :close-on-click-modal="false"
    >
      <template v-if="dialog === 'create' || dialog === 'edit'">
        <div class="field mb-4">
          <label>类别</label>
          <el-select
            v-model="form.kind"
            aria-label="身份资料类别"
            style="width: 100%"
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
        </div>
        <div v-if="form.kind === 'other'" class="field mb-4">
          <label>名称</label>
          <el-input
            v-model="form.label"
            aria-label="身份资料名称"
            placeholder="如：微信"
            data-testid="identity-label-input"
          />
        </div>
        <div class="field">
          <label>内容</label>
          <el-input
            v-model="form.value"
            aria-label="身份资料内容"
            data-testid="identity-value-input"
            @keyup.enter="save"
          />
        </div>
        <p class="xs muted mt-3">身份资料不会自动从简历提取；保存后仅手动维护。</p>
      </template>
      <template v-else-if="dialog === 'delete'">
        <p class="dim">
          确认删除「{{ pendingField(pendingId)?.label }}」（{{ pendingField(pendingId)?.value }}）吗？已生成记录中的字段快照不受影响。
        </p>
      </template>
      <p v-if="error" role="alert" class="status-bar status-err mt-3">{{ error }}</p>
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
  </div>
</template>
