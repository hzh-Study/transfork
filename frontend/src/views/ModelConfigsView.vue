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
  <main class="mx-auto min-h-screen max-w-5xl px-5 py-12 sm:px-8">
    <header class="mb-8 flex flex-wrap items-end justify-between gap-4 border-b border-slate-200 pb-6">
      <div>
        <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
        <h1 class="text-3xl font-semibold tracking-tight text-slate-900">模型配置</h1>
        <p class="mt-2 max-w-3xl text-slate-600">本实例的可信使用者共享这些配置。任何可访问者都可以发起可能产生费用的模型请求；配置数据保存在本地数据库，API Key 以加密形式保存。</p>
      </div>
      <el-button type="primary" @click="beginCreate">新建配置</el-button>
    </header>

    <p v-if="status" role="status" class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{{ status }}</p>
    <p v-if="error && !dialog" role="alert" class="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900">{{ error }}</p>

    <section v-if="loading" class="py-12 text-center text-slate-500">正在读取模型配置…</section>
    <section v-else-if="configs.length === 0" class="rounded-2xl border border-dashed border-slate-300 px-6 py-14 text-center text-slate-600">还没有模型配置。创建配置后可先测试连接；连接测试不会发送简历。</section>
    <section v-else class="space-y-4">
      <article v-for="config in configs" :key="config.id" :aria-label="config.name" class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <h2 class="text-lg font-semibold text-slate-900">{{ config.name }}</h2>
              <span v-if="config.is_selected" class="rounded-full bg-teal-50 px-3 py-1 text-xs font-medium text-teal-800">当前配置</span>
            </div>
            <p class="mt-2 break-all text-sm text-slate-600">Base URL：{{ config.base_url }}</p>
            <p class="mt-1 text-sm text-slate-600">模型：{{ config.model_name }}</p>
            <p class="mt-1 text-sm text-slate-600">API Key：<span>{{ config.api_key_masked }}</span></p>
          </div>
          <div class="flex flex-wrap gap-2">
            <el-button v-if="!config.is_selected" size="small" aria-label="设为当前配置" @click="select(config)">设为当前配置</el-button>
            <el-button size="small" @click="beginTest(config)">测试连接</el-button>
            <el-button size="small" @click="beginEdit(config)">编辑</el-button>
            <el-button v-if="config.has_api_key" size="small" type="warning" plain @click="clearKey(config)">删除 API Key</el-button>
            <el-button size="small" type="danger" plain @click="beginDelete(config)">删除</el-button>
          </div>
        </div>
      </article>
    </section>

    <p v-if="status.startsWith('连接失败')" class="mt-5 text-sm text-rose-800" role="alert">
      {{ error }}
      <el-button v-if="technicalDetail" text size="small" @click="showTechnicalDetail = !showTechnicalDetail">{{ showTechnicalDetail ? '隐藏技术错误详情' : '查看技术错误详情' }}</el-button>
      <span v-if="showTechnicalDetail" class="mt-2 block rounded-lg bg-slate-100 p-3 font-mono text-xs text-slate-700">{{ technicalDetail }}</span>
    </p>

    <el-dialog v-model="dialog" :title="dialog === 'test' ? '连接测试说明' : dialog === 'delete' ? '删除模型配置' : editingId === null ? '新建模型配置' : '编辑模型配置'" width="min(560px, 92vw)" :close-on-click-modal="false">
      <template v-if="dialog === 'create' || dialog === 'edit'">
        <label class="mb-1 block text-sm font-medium">配置名称</label>
        <el-input v-model="form.name" aria-label="配置名称" class="mb-4" />
        <label class="mb-1 block text-sm font-medium">Base URL</label>
        <el-input v-model="form.base_url" aria-label="Base URL" class="mb-4" placeholder="https://api.example.com/v1" />
        <label class="mb-1 block text-sm font-medium">模型名称</label>
        <el-input v-model="form.model_name" aria-label="模型名称" class="mb-4" />
        <label class="mb-1 block text-sm font-medium">API Key</label>
        <el-input v-model="form.api_key" aria-label="API Key" type="password" show-password autocomplete="new-password" :placeholder="editingId === null ? '填写模型服务 API Key' : '留空则保留已保存的 API Key'" />
        <p class="mt-2 text-xs text-slate-500">保存后 API Key 只显示掩码；服务地址变化后需重新确认简历外发。</p>
      </template>
      <template v-else-if="dialog === 'test'">
        <p class="leading-6 text-slate-700">连接测试会向目标模型服务发送 API Key 和最小测试请求，不会发送任何简历、原始简历文本或结构化内容。</p>
        <p class="mt-3 leading-6 text-slate-700">此测试不会授予简历外发授权；后续 AI 操作仍会单独预览实际发送内容并取得必要确认。模型服务可能按自身政策计费。</p>
      </template>
      <template v-else-if="dialog === 'delete'">
        <p class="leading-6 text-slate-700">确认永久删除配置“{{ selectedForDeletion?.name }}”吗？对应 API Key 和该配置此前的简历外发确认也会删除，无法在应用内恢复。</p>
      </template>
      <p v-if="error" role="alert" class="mt-4 rounded-lg bg-rose-50 p-3 text-sm text-rose-800">{{ error }}</p>
      <template #footer>
        <el-button @click="dialog = null">取消</el-button>
        <el-button v-if="dialog === 'create' || dialog === 'edit'" type="primary" @click="save">保存配置</el-button>
        <el-button v-else-if="dialog === 'test'" type="primary" @click="confirmTest">确认并测试</el-button>
        <el-button v-else-if="dialog === 'delete'" type="danger" @click="confirmDelete">确认删除</el-button>
      </template>
    </el-dialog>
  </main>
</template>
