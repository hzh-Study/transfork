<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { clearModelConfigApiKey, createModelConfig, deleteModelConfig, listModelConfigs, selectModelConfig, testModelConfig, updateModelConfig } from '../domain/model-config-api'
import type { ModelConfig, ModelConfigInput } from '../domain/model-config-api'

const configs = ref<ModelConfig[]>([])
const loading = ref(false)
const error = ref('')
const status = ref('')
const technicalDetail = ref('')
const showTechnicalDetail = ref(false)
const dialog = ref<'create' | 'edit' | 'test' | 'delete' | null>(null)
const editingId = ref<number | null>(null)
const pendingId = ref<number | null>(null)
const form = ref<ModelConfigInput>({ name: '', base_url: '', model_name: '', api_key: '' })
const selectedForDeletion = computed(() => configs.value.find((config) => config.id === pendingId.value))

async function refresh() {
  loading.value = true
  try { configs.value = await listModelConfigs() }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '读取模型配置失败。' }
  finally { loading.value = false }
}

onMounted(refresh)

function beginCreate() {
  form.value = { name: '', base_url: '', model_name: '', api_key: '' }
  editingId.value = null
  dialog.value = 'create'
  error.value = ''
}

function beginEdit(config: ModelConfig) {
  form.value = { name: config.name, base_url: config.base_url, model_name: config.model_name, api_key: '' }
  editingId.value = config.id
  dialog.value = 'edit'
  error.value = ''
}

async function save() {
  error.value = ''
  if (!form.value.name.trim() || !form.value.base_url.trim() || !form.value.model_name.trim() || (editingId.value === null && !form.value.api_key?.trim())) {
    error.value = '请填写配置名称、Base URL、模型名称和 API Key。'
    return
  }
  try {
    if (editingId.value === null) await createModelConfig(form.value)
    else await updateModelConfig(editingId.value, form.value)
    dialog.value = null
    status.value = '模型配置已保存。'
    await refresh()
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '模型配置保存失败。' }
}

async function select(config: ModelConfig) {
  error.value = ''
  try {
    await selectModelConfig(config.id)
    status.value = `已切换到配置“${config.name}”。`
    await refresh()
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '切换配置失败。' }
}

function beginTest(config: ModelConfig) {
  pendingId.value = config.id
  dialog.value = 'test'
  error.value = ''
  technicalDetail.value = ''
  showTechnicalDetail.value = false
}

async function confirmTest() {
  if (pendingId.value === null) return
  const id = pendingId.value
  dialog.value = null
  error.value = ''
  status.value = '正在测试连接…'
  try {
    const result = await testModelConfig(id)
    if (result.success) {
      status.value = `连接成功：${result.category}`
      return
    }
    status.value = `连接失败：${result.category}`
    error.value = result.category
    technicalDetail.value = result.technical_detail ?? ''
  } catch (cause) {
    status.value = '连接测试失败。'
    error.value = cause instanceof Error ? cause.message : '连接测试失败，请检查配置。'
    technicalDetail.value = '应用无法完成连接测试。'
  }
}

function beginDelete(config: ModelConfig) {
  pendingId.value = config.id
  dialog.value = 'delete'
  error.value = ''
}

async function clearKey(config: ModelConfig) {
  if (!window.confirm(`确认删除配置“${config.name}”的 API Key 吗？之后连接测试和简历外发都需要重新配置并确认。`)) return
  try {
    await clearModelConfigApiKey(config.id)
    status.value = `已删除配置“${config.name}”的 API Key。`
    await refresh()
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '删除 API Key 失败。' }
}

async function confirmDelete() {
  if (pendingId.value === null) return
  const config = selectedForDeletion.value
  try {
    await deleteModelConfig(pendingId.value)
    dialog.value = null
    status.value = `已删除配置“${config?.name ?? ''}”及其 API Key 和关联确认。`
    await refresh()
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '删除配置失败。' }
}
</script>

<template>
  <div class="stack" data-od-id="page-model-configs">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / MODEL CONFIGS</div>
      <div class="row-between">
        <h1>模型配置</h1>
        <el-button type="primary" @click="beginCreate">新建配置</el-button>
      </div>
      <p class="page-lead">
        本实例的可信使用者共享这些配置。任何可访问者都可以发起可能产生费用的模型请求；配置数据保存在本地数据库，API Key 以加密形式保存。
      </p>
    </header>

    <p v-if="status" role="status" class="status-bar status-ok">{{ status }}</p>
    <p v-if="error && !dialog" role="alert" class="status-bar status-err">{{ error }}</p>

    <section v-if="loading" class="loading">正在读取模型配置</section>
    <section v-else-if="configs.length === 0" class="empty">
      还没有模型配置。创建配置后可先测试连接；连接测试不会发送简历。
    </section>
    <section v-else class="stack-sm" data-od-id="list-model-configs">
      <article
        v-for="config in configs"
        :key="config.id"
        :aria-label="config.name"
        class="list-row"
        data-od-id="model-config-card"
      >
        <div class="grow">
          <div class="list-title">
            <h2 style="font-size: var(--text-base); font-weight: 600; letter-spacing: -0.01em">
              {{ config.name }}
            </h2>
            <span v-if="config.is_selected" class="tag tag-solid">当前配置</span>
          </div>
          <dl class="kv mt-2">
            <dt>Base URL</dt>
            <dd class="mono">{{ config.base_url }}</dd>
            <dt>模型</dt>
            <dd class="mono">{{ config.model_name }}</dd>
            <dt>API Key</dt>
            <dd class="mono">{{ config.api_key_masked }}</dd>
          </dl>
        </div>
        <div class="list-actions">
          <el-button v-if="!config.is_selected" size="small" aria-label="设为当前配置" @click="select(config)">设为当前配置</el-button>
          <el-button size="small" @click="beginTest(config)">测试连接</el-button>
          <el-button size="small" @click="beginEdit(config)">编辑</el-button>
          <span class="btn-group-sep" aria-hidden="true"></span>
          <el-button v-if="config.has_api_key" size="small" type="warning" plain @click="clearKey(config)">删除 API Key</el-button>
          <el-button size="small" type="danger" plain @click="beginDelete(config)">删除</el-button>
        </div>
      </article>
    </section>

    <template v-if="status.startsWith('连接失败')">
      <div role="alert" class="status-bar status-err">
        <span class="grow">{{ error }}</span>
        <el-button v-if="technicalDetail" text size="small" @click="showTechnicalDetail = !showTechnicalDetail">
          {{ showTechnicalDetail ? '隐藏技术错误详情' : '查看技术错误详情' }}
        </el-button>
      </div>
      <pre v-if="showTechnicalDetail" class="pre mt-2">{{ technicalDetail }}</pre>
    </template>

    <el-dialog
      v-model="dialog"
      :title="dialog === 'test' ? '连接测试说明' : dialog === 'delete' ? '删除模型配置' : editingId === null ? '新建模型配置' : '编辑模型配置'"
      width="min(560px, 92vw)"
      :close-on-click-modal="false"
    >
      <template v-if="dialog === 'create' || dialog === 'edit'">
        <div class="field mb-4">
          <label>配置名称</label>
          <el-input v-model="form.name" aria-label="配置名称" />
        </div>
        <div class="field mb-4">
          <label>Base URL</label>
          <el-input v-model="form.base_url" aria-label="Base URL" placeholder="https://api.example.com/v1" />
        </div>
        <div class="field mb-4">
          <label>模型名称</label>
          <el-input v-model="form.model_name" aria-label="模型名称" />
        </div>
        <div class="field">
          <label>API Key</label>
          <el-input
            v-model="form.api_key"
            aria-label="API Key"
            type="password"
            show-password
            autocomplete="new-password"
            :placeholder="editingId === null ? '填写模型服务 API Key' : '留空则保留已保存的 API Key'"
          />
        </div>
        <p class="xs muted mt-3">保存后 API Key 只显示掩码；服务地址变化后需重新确认简历外发。</p>
      </template>
      <template v-else-if="dialog === 'test'">
        <p class="small">连接测试会向目标模型服务发送 API Key 和最小测试请求，不会发送任何简历、原始简历文本或结构化内容。</p>
        <p class="small mt-3">
          此测试不会授予简历外发授权；后续 AI 操作仍会单独预览实际发送内容并取得必要确认。模型服务可能按自身政策计费。
        </p>
      </template>
      <template v-else-if="dialog === 'delete'">
        <p class="small">确认永久删除配置“{{ selectedForDeletion?.name }}”吗？对应 API Key 和该配置此前的简历外发确认也会删除，无法在应用内恢复。</p>
      </template>
      <p v-if="error" role="alert" class="status-bar status-err mt-4">{{ error }}</p>
      <template #footer>
        <el-button @click="dialog = null">取消</el-button>
        <el-button v-if="dialog === 'create' || dialog === 'edit'" type="primary" @click="save">保存配置</el-button>
        <el-button v-else-if="dialog === 'test'" type="primary" @click="confirmTest">确认并测试</el-button>
        <el-button v-else-if="dialog === 'delete'" type="danger" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </div>
</template>
