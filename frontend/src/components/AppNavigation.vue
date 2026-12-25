<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import { useJobTargetsStore } from '../stores/jobTargets'
import type {
  CompareModule,
  CompareStatus,
  ResumeVersion,
  ResumeVersionCompare,
  ResumeVersionImpact,
} from '../domain/resume-versions-api'
import type { JobTarget, JobTargetImpact } from '../domain/job-targets-api'
import { JOB_CATEGORIES } from '../domain/role-rules'

const versionsStore = useResumeVersionsStore()
const jobTargetsStore = useJobTargetsStore()
const router = useRouter()
const route = useRoute()

/** 移动端侧边导航开合（<900px 时由顶栏 ≡ 按钮切换） */
const sideOpen = ref(false)
watch(
  () => route.fullPath,
  () => {
    sideOpen.value = false
  },
)

const versionsOpen = ref(false)
const runningOpen = ref(false)
const createName = ref('')
const createActionError = ref('')
const editingId = ref<number | null>(null)
const editForm = ref({ name: '', job_category: null as string | null, target_role: '', industry: '', company: '' })
const impactOpen = ref(false)
const impactLoading = ref(false)
const impact = ref<ResumeVersionImpact | null>(null)
const impactError = ref('')
const actionError = ref('')
const compareOpen = ref(false)
const compareLoading = ref(false)
const compareError = ref('')
const compareResult = ref<ResumeVersionCompare | null>(null)
const metaStatusText = computed(() => {
  if (versionsStore.metaSaveStatus === 'saving') return '保存中…'
  if (versionsStore.metaSaveStatus === 'failed') return '保存失败'
  return '已保存'
})

// 岗位目标管理（工单 07）
const targetsOpen = ref(false)
const targetCreateForm = ref({ jd: '', position_name: '', company: '' })
const targetCreateError = ref('')
const targetActionError = ref('')
const targetEditingId = ref<number | null>(null)
const targetEditForm = ref({ position_name: '', jd: '', company: '' })
const targetImpactOpen = ref(false)
const targetImpactLoading = ref(false)
const targetImpact = ref<JobTargetImpact | null>(null)
const targetImpactError = ref('')
const targetStatusText = computed(() => {
  if (jobTargetsStore.saveStatus === 'saving') return '保存中…'
  if (jobTargetsStore.saveStatus === 'failed') return '保存失败'
  return '已保存'
})
const targetVersionName = computed(() => versionsStore.selected?.name ?? '暂无版本')

const TASK_TYPE_LABELS: Record<string, string> = {
  entry_optimization: '单条经历优化',
  full_resume_polish: '全文润色',
  resume_diagnosis: '全文诊断',
}

const COMPARE_LABELS: Record<CompareStatus, string> = {
  added: '新增',
  removed: '删除',
  modified: '修改',
  unchanged: '无变化',
}
const COMPARE_TAG_TYPES: Record<CompareStatus, 'success' | 'danger' | 'warning' | 'info'> = {
  added: 'success',
  removed: 'danger',
  modified: 'warning',
  unchanged: 'info',
}

const selectedName = computed(() => versionsStore.selected?.name ?? '暂无版本')
const changedModules = computed(
  () => (compareResult.value?.modules ?? []).filter((module) => module.status !== 'unchanged'),
)
const unchangedModuleCount = computed(
  () => (compareResult.value?.modules ?? []).filter((module) => module.status === 'unchanged').length,
)
const rawDiffRows = computed(() => {
  const rows: Array<{ op: 'equal' | 'insert' | 'delete'; line: string }> = []
  for (const op of compareResult.value?.raw_text.ops ?? []) {
    for (const line of op.lines) rows.push({ op: op.op, line })
  }
  return rows
})

function changedEntries(module: CompareModule) {
  return module.entries.filter((entry) => entry.status !== 'unchanged')
}

onMounted(async () => {
  await versionsStore.load()
  await versionsStore.refreshRunningTasks()
})

function versionMeta(version: ResumeVersion) {
  const parts = [version.target_role, version.industry, version.company].filter(Boolean)
  return parts.length ? parts.join(' · ') : '未填写目标岗位/行业/投递公司'
}

async function openVersions() {
  actionError.value = ''
  await versionsStore.load()
  versionsOpen.value = true
}

async function openRunning() {
  await versionsStore.refreshRunningTasks()
  runningOpen.value = true
}

async function submitCreate() {
  const name = createName.value.trim()
  if (!name) {
    createActionError.value = '版本名称不能为空'
    return
  }
  createActionError.value = ''
  try {
    await versionsStore.create({ name })
    createName.value = ''
    actionError.value = ''
  } catch (cause) {
    createActionError.value = cause instanceof Error ? cause.message : '新建简历版本失败。'
  }
}

async function switchTo(versionId: number) {
  actionError.value = ''
  try {
    await versionsStore.select(versionId)
  } catch (cause) {
    actionError.value = cause instanceof Error ? cause.message : '切换简历版本失败。'
  }
}

async function duplicateVersion(versionId: number) {
  actionError.value = ''
  try {
    await versionsStore.duplicate(versionId)
  } catch (cause) {
    actionError.value = cause instanceof Error ? cause.message : '复制简历版本失败。'
  }
}

function beginEdit(version: ResumeVersion) {
  editingId.value = version.id
  editForm.value = {
    name: version.name,
    job_category: version.job_category,
    target_role: version.target_role ?? '',
    industry: version.industry ?? '',
    company: version.company ?? '',
  }
  actionError.value = ''
}

async function cancelEdit() {
  clearTimeout(metaTimer)
  metadataSaveGeneration += 1
  const id = editingId.value
  if (id !== null && versionsStore.metaSaveStatus === 'saving') {
    try {
      const form = editForm.value
      await versionsStore.updateMetadata(id, {
        name: form.name,
        job_category: form.job_category,
        target_role: form.target_role.trim() || null,
        industry: form.industry.trim() || null,
        company: form.company.trim() || null,
      })
    } catch {
      return
    }
  }
  editingId.value = null
}

let metaTimer: ReturnType<typeof setTimeout> | undefined
let metadataSaveGeneration = 0
function queueMetadataSave() {
  if (editingId.value === null) return
  versionsStore.metaSaveStatus = 'saving'
  const generation = ++metadataSaveGeneration
  clearTimeout(metaTimer)
  metaTimer = setTimeout(async () => {
    const id = editingId.value
    if (id === null || generation !== metadataSaveGeneration) return
    const form = editForm.value
    try {
      await versionsStore.updateMetadata(id, {
        name: form.name,
        job_category: form.job_category,
        target_role: form.target_role.trim() || null,
        industry: form.industry.trim() || null,
        company: form.company.trim() || null,
      })
    } catch {
      /* 状态由 store.metaSaveStatus 与 error 展示 */
    }
  }, 400)
}

async function beginDelete(version: ResumeVersion) {
  impactOpen.value = true
  impactLoading.value = true
  impactError.value = ''
  impact.value = null
  try {
    impact.value = await versionsStore.fetchDeletionImpact(version.id)
  } catch (cause) {
    impactError.value = cause instanceof Error ? cause.message : '读取删除影响失败。'
  } finally {
    impactLoading.value = false
  }
}

async function confirmDeleteVersion() {
  if (!impact.value) return
  try {
    await versionsStore.remove(impact.value.version.id)
    impactOpen.value = false
    impact.value = null
    editingId.value = null
  } catch (cause) {
    impactError.value = cause instanceof Error ? cause.message : '删除简历版本失败。'
  }
}

/** 打开比较对话框：当前选中版本 对照 该版本（只读，由服务端保证）。 */
async function beginCompare(version: ResumeVersion) {
  compareOpen.value = true
  compareLoading.value = true
  compareError.value = ''
  compareResult.value = null
  try {
    compareResult.value = await versionsStore.fetchCompare(version.id)
  } catch (cause) {
    compareError.value = cause instanceof Error ? cause.message : '读取比较结果失败。'
  } finally {
    compareLoading.value = false
  }
}

/** 从差异回到对应版本查看内容：对照版本需先切换为当前选中。 */
async function viewComparedContent(side: { id: number }) {
  compareError.value = ''
  try {
    if (side.id !== compareResult.value?.base.id) {
      await versionsStore.select(side.id)
    }
    compareOpen.value = false
    versionsOpen.value = false
    await router.push('/')
  } catch (cause) {
    compareError.value = cause instanceof Error ? cause.message : '切换简历版本失败。'
  }
}

async function viewRunningVersion(taskResumeId: number | null) {
  runningOpen.value = false
  if (taskResumeId === null) return
  try {
    await versionsStore.select(taskResumeId)
    router.push('/')
  } catch (cause) {
    actionError.value = cause instanceof Error ? cause.message : '切换简历版本失败。'
  }
}

// ---------------------------------------------------------------------------
// 岗位目标管理（工单 07）
// ---------------------------------------------------------------------------

async function openJobTargets() {
  targetActionError.value = ''
  targetCreateError.value = ''
  targetImpactOpen.value = false
  await versionsStore.load()
  const versionId = versionsStore.selectedId
  if (versionId === null) {
    targetActionError.value = '尚无简历版本，无法管理岗位目标。'
    targetsOpen.value = true
    return
  }
  await jobTargetsStore.load(versionId)
  targetsOpen.value = true
}

async function submitCreateTarget() {
  const jd = targetCreateForm.value.jd
  if (!jd.trim()) {
    targetCreateError.value = 'JD 不能为空'
    return
  }
  targetCreateError.value = ''
  try {
    await jobTargetsStore.create({
      jd,
      position_name: targetCreateForm.value.position_name.trim() || undefined,
      company: targetCreateForm.value.company.trim() || null,
    })
    targetCreateForm.value = { jd: '', position_name: '', company: '' }
  } catch (cause) {
    targetCreateError.value = cause instanceof Error ? cause.message : '新建岗位目标失败。'
  }
}

function beginEditTarget(target: JobTarget) {
  targetEditingId.value = target.id
  targetEditForm.value = {
    position_name: target.position_name,
    jd: target.jd,
    company: target.company ?? '',
  }
  jobTargetsStore.saveStatus = 'saved'
}

async function cancelEditTarget() {
  clearTimeout(targetTimer)
  const id = targetEditingId.value
  if (id !== null && jobTargetsStore.saveStatus === 'saving') {
    const form = targetEditForm.value
    if (!form.jd.trim()) {
      jobTargetsStore.saveStatus = 'failed'
      jobTargetsStore.error = 'JD 不能为空'
      return
    }
    try {
      await jobTargetsStore.update(id, {
        position_name: form.position_name,
        jd: form.jd,
        company: form.company.trim() || null,
      })
    } catch {
      return
    }
  }
  targetEditingId.value = null
}

let targetTimer: ReturnType<typeof setTimeout> | undefined
let targetSaveGeneration = 0
/** 编辑自动保存：字段变化 400ms 防抖后落库（与版本元数据自动保存同款）。 */
function queueTargetSave() {
  if (targetEditingId.value === null) return
  jobTargetsStore.saveStatus = 'saving'
  const generation = ++targetSaveGeneration
  clearTimeout(targetTimer)
  targetTimer = setTimeout(async () => {
    const id = targetEditingId.value
    if (id === null || generation !== targetSaveGeneration) return
    const form = targetEditForm.value
    if (!form.jd.trim()) {
      // JD 必填：不发起请求，等待用户补全；不丢已输入内容
      jobTargetsStore.saveStatus = 'failed'
      jobTargetsStore.error = 'JD 不能为空'
      return
    }
    try {
      await jobTargetsStore.update(id, {
        position_name: form.position_name,
        jd: form.jd,
        company: form.company.trim() || null,
      })
    } catch {
      /* 状态由 jobTargetsStore.saveStatus 与 error 展示 */
    }
  }, 400)
}

function toggleSelectTarget(target: JobTarget) {
  jobTargetsStore.select(jobTargetsStore.selectedTargetId === target.id ? null : target.id)
}

async function beginDeleteTarget(target: JobTarget) {
  targetImpactOpen.value = true
  targetImpactLoading.value = true
  targetImpactError.value = ''
  targetImpact.value = null
  try {
    targetImpact.value = await jobTargetsStore.fetchDeletionImpact(target.id)
  } catch (cause) {
    targetImpactError.value = cause instanceof Error ? cause.message : '读取删除影响失败。'
  } finally {
    targetImpactLoading.value = false
  }
}

async function confirmDeleteTarget() {
  if (!targetImpact.value) return
  try {
    await jobTargetsStore.remove(targetImpact.value.target.id)
    targetImpactOpen.value = false
    targetImpact.value = null
    targetEditingId.value = null
  } catch (cause) {
    targetImpactError.value = cause instanceof Error ? cause.message : '删除岗位目标失败。'
  }
}

function targetSummary(target: JobTarget) {
  const parts = [target.company].filter(Boolean)
  return parts.length ? parts.join(' · ') : '未填写招聘公司'
}

function targetJdPreview(target: JobTarget) {
  const lines = target.jd.split('\n').map((line) => line.trim()).filter(Boolean)
  return lines.slice(0, 2).join(' / ') || '（空）'
}
</script>

<template>
  <div class="app">
    <!-- 顶栏：Apple 深色导航条 -->
    <header class="topbar">
      <button
        class="btn btn-sm menu-toggle"
        aria-label="打开导航菜单"
        :aria-expanded="sideOpen"
        @click="sideOpen = !sideOpen"
      >
        ≡
      </button>
      <div class="brand">
        <span class="brand-logo">OFFRESUME</span>
        <span class="brand-sub">离简AI</span>
      </div>
      <div class="topbar-spacer"></div>
      <div class="topbar-pills">
        <button
          class="btn btn-sm pill-optional"
          aria-label="跨版本运行任务"
          data-testid="running-tasks-button"
          @click="openRunning"
        >
          运行中任务 <span class="mono">{{ versionsStore.runningTasks.length }}</span>
        </button>
        <button
          class="btn btn-sm pill-optional"
          aria-label="打开岗位目标管理"
          data-testid="job-targets-button"
          @click="openJobTargets"
        >
          岗位目标
        </button>
        <button
          class="btn btn-sm"
          aria-label="打开简历版本管理"
          data-testid="versions-button"
          @click="openVersions"
        >
          当前版本：{{ selectedName }}
        </button>
      </div>
    </header>

    <div class="layout">
      <!-- 侧边导航 -->
      <nav class="side" aria-label="页面导航" :class="{ open: sideOpen }">
        <div class="nav-group">
          <div class="nav-group-title">QUEST / 求职流程</div>
          <RouterLink class="nav-item" to="/" data-testid="nav-resume" exact-active-class="active">简历<span class="nav-key">01</span></RouterLink>
          <RouterLink class="nav-item" to="/career-profile" data-testid="nav-career-profile" exact-active-class="active">职业档案<span class="nav-key">02</span></RouterLink>
          <RouterLink class="nav-item" to="/identity" data-testid="nav-identity" exact-active-class="active">身份资料<span class="nav-key">03</span></RouterLink>
          <RouterLink class="nav-item" to="/diagnosis" data-testid="nav-diagnosis" exact-active-class="active">全文诊断<span class="nav-key">04</span></RouterLink>
          <RouterLink class="nav-item" to="/matching" data-testid="nav-matching" exact-active-class="active">岗位匹配<span class="nav-key">05</span></RouterLink>
          <RouterLink class="nav-item" to="/targeted-optimization" data-testid="nav-targeted-optimization" exact-active-class="active">岗位定向优化<span class="nav-key">06</span></RouterLink>
          <RouterLink class="nav-item" to="/interview" data-testid="nav-interview" exact-active-class="active">面试准备<span class="nav-key">07</span></RouterLink>
          <RouterLink class="nav-item" to="/job-documents" data-testid="nav-job-documents" exact-active-class="active">求职文档<span class="nav-key">08</span></RouterLink>
        </div>
        <div class="nav-group">
          <div class="nav-group-title">CHECK / 检查</div>
          <RouterLink class="nav-item" to="/ats" data-testid="nav-ats" exact-active-class="active">ATS 检测<span class="nav-key">09</span></RouterLink>
          <RouterLink class="nav-item" to="/risk" data-testid="nav-risk-check" exact-active-class="active">风险检测<span class="nav-key">10</span></RouterLink>
          <RouterLink class="nav-item" to="/results" data-testid="nav-results" exact-active-class="active">结果记录<span class="nav-key">11</span></RouterLink>
        </div>
        <div class="nav-group">
          <div class="nav-group-title">SYSTEM / 设置</div>
          <RouterLink class="nav-item" to="/settings/models" data-testid="nav-models" exact-active-class="active">模型配置<span class="nav-key">12</span></RouterLink>
          <RouterLink class="nav-item" to="/settings/templates" data-testid="templates-nav" exact-active-class="active">自定义模板<span class="nav-key">13</span></RouterLink>
          <RouterLink class="nav-item" to="/settings/instance" data-testid="nav-instance" exact-active-class="active">实例设置<span class="nav-key">14</span></RouterLink>
          <RouterLink class="nav-item" to="/settings/backup" data-testid="nav-backup" exact-active-class="active">备份与恢复<span class="nav-key">15</span></RouterLink>
        </div>

        <p class="xs muted" style="margin-top: 24px; padding: 0 8px; line-height: 1.7">
          OffResume · 本地结构化简历工作台<br />数据保存在本机实例数据库
        </p>
      </nav>
      <div v-if="sideOpen" class="side-backdrop" @click="sideOpen = false"></div>

      <!-- 页面内容 -->
      <main class="main">
        <p v-if="versionsStore.error" role="alert" class="status-bar status-err mb-4">
          {{ versionsStore.error }}
        </p>
        <slot />
      </main>
    </div>
  </div>

  <el-dialog v-model="versionsOpen" title="简历版本" width="min(760px, 94vw)" :close-on-click-modal="false">
    <p class="mb-3 text-sm text-slate-600">版本按最近更新时间倒序。切换只影响后续操作，既有任务和记录仍归属创建时的版本。</p>
    <p v-if="actionError" role="alert" class="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">{{ actionError }}</p>

    <form class="mb-4 flex flex-wrap items-end gap-2 rounded-xl bg-slate-50 p-3" aria-label="新建简历版本" @submit.prevent="submitCreate">
      <div class="min-w-48 flex-1">
        <label for="new-version-name" class="mb-1 block text-sm font-medium text-slate-700">新建空白版本名称</label>
        <el-input id="new-version-name" v-model="createName" placeholder="例如：投递-前端工程师" aria-label="新版本名称" />
      </div>
      <el-button type="primary" native-type="submit">新建空白版本</el-button>
    </form>
    <p v-if="createActionError" role="alert" class="mb-3 text-sm text-rose-600">{{ createActionError }}</p>

    <ul class="space-y-3" aria-label="简历版本列表">
      <li
        v-for="version in versionsStore.versions"
        :key="version.id"
        class="rounded-xl border p-3"
        :class="version.is_selected ? 'border-teal-500 bg-teal-50' : 'border-slate-200'"
        :data-testid="`version-item-${version.id}`"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="min-w-0">
            <p class="flex flex-wrap items-center gap-2 font-semibold text-slate-900">
              <span>{{ version.name }}</span>
              <el-tag v-if="version.is_selected" size="small" type="success" effect="dark">当前选中</el-tag>
              <el-tag v-if="version.is_blank" size="small" type="info">空白</el-tag>
              <el-tag v-if="version.is_stale" size="small" type="warning">过期</el-tag>
            </p>
            <p class="mt-1 text-sm text-slate-600">{{ versionMeta(version) }}</p>
            <p class="mt-0.5 text-xs text-slate-400">岗位类别：{{ version.job_category ?? '未设置' }}</p>
          </div>
          <div class="flex flex-wrap gap-2">
            <el-button v-if="!version.is_selected" size="small" :aria-label="`切换到${version.name}`" @click="switchTo(version.id)">切换</el-button>
            <el-button
              v-if="!version.is_selected"
              size="small"
              :aria-label="`比较${version.name}`"
              data-testid="compare-version-button"
              @click="beginCompare(version)"
            >
              比较
            </el-button>
            <el-button size="small" :aria-label="`复制${version.name}`" @click="duplicateVersion(version.id)">复制</el-button>
            <el-button size="small" :aria-label="`编辑${version.name}信息`" @click="beginEdit(version)">编辑</el-button>
            <el-button size="small" type="danger" plain :aria-label="`删除${version.name}`" @click="beginDelete(version)">删除</el-button>
          </div>
        </div>

        <form
          v-if="editingId === version.id"
          class="mt-3 grid gap-3 rounded-lg bg-white p-3 sm:grid-cols-2"
          :aria-label="`编辑${version.name}信息`"
          @submit.prevent="queueMetadataSave"
        >
          <div>
            <label class="mb-1 block text-xs font-medium text-slate-600" :for="`edit-name-${version.id}`">版本名称</label>
            <el-input :id="`edit-name-${version.id}`" v-model="editForm.name" aria-label="版本名称" @input="queueMetadataSave" />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-slate-600" :for="`edit-category-${version.id}`">默认岗位类别</label>
            <el-select
              :id="`edit-category-${version.id}`"
              v-model="editForm.job_category"
              clearable
              placeholder="七类岗位或通用"
              aria-label="默认岗位类别"
              class="w-full"
              @change="queueMetadataSave"
            >
              <el-option v-for="category in JOB_CATEGORIES" :key="category" :label="category" :value="category" />
            </el-select>
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-slate-600" :for="`edit-role-${version.id}`">目标岗位</label>
            <el-input :id="`edit-role-${version.id}`" v-model="editForm.target_role" placeholder="可留空" aria-label="目标岗位" @input="queueMetadataSave" />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-slate-600" :for="`edit-industry-${version.id}`">行业</label>
            <el-input :id="`edit-industry-${version.id}`" v-model="editForm.industry" placeholder="可留空" aria-label="行业" @input="queueMetadataSave" />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-slate-600" :for="`edit-company-${version.id}`">投递公司</label>
            <el-input :id="`edit-company-${version.id}`" v-model="editForm.company" placeholder="可留空" aria-label="投递公司" @input="queueMetadataSave" />
          </div>
          <div class="flex items-end justify-between gap-2 sm:col-span-2">
            <span role="status" class="text-xs" :class="versionsStore.metaSaveStatus === 'failed' ? 'text-rose-600' : 'text-slate-500'">
              {{ metaStatusText }}
            </span>
            <el-button size="small" @click="cancelEdit">完成编辑</el-button>
          </div>
        </form>
      </li>
      <li v-if="!versionsStore.versions.length" class="rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
        尚无简历版本。粘贴内容保存或新建空白版本后会出现。
      </li>
    </ul>
    <template #footer>
      <el-button @click="versionsOpen = false">关闭</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="compareOpen" title="比较简历版本" width="min(880px, 94vw)" :close-on-click-modal="false">
    <div v-if="compareLoading" class="py-6 text-center text-sm text-slate-500">正在读取比较结果…</div>
    <p v-else-if="compareError" role="alert" class="text-sm text-rose-600">{{ compareError }}</p>
    <template v-else-if="compareResult">
      <p class="mb-3 text-xs text-slate-500">
        以下为对照版本相对当前选中版本的差异：新增＝仅对照版本有，删除＝仅当前版本有，修改＝两边内容不同。比较为只读操作，不修改任何版本或记录。
      </p>

      <div class="mb-4 grid gap-2 sm:grid-cols-2">
        <div class="rounded-xl border border-teal-200 bg-teal-50 p-3" data-testid="compare-base-panel">
          <p class="flex flex-wrap items-center gap-2 font-semibold text-slate-900">
            <span>当前版本：{{ compareResult.base.name }}</span>
            <el-tag v-if="compareResult.base.is_stale" type="warning" effect="dark" size="small">已过期</el-tag>
          </p>
          <el-button
            class="mt-2"
            size="small"
            :aria-label="`查看${compareResult.base.name}内容`"
            @click="viewComparedContent(compareResult.base)"
          >
            查看该版本内容
          </el-button>
        </div>
        <div class="rounded-xl border border-slate-200 bg-slate-50 p-3" data-testid="compare-other-panel">
          <p class="flex flex-wrap items-center gap-2 font-semibold text-slate-900">
            <span>对照版本：{{ compareResult.other.name }}</span>
            <el-tag v-if="compareResult.other.is_stale" type="warning" effect="dark" size="small">已过期</el-tag>
          </p>
          <el-button
            class="mt-2"
            size="small"
            :aria-label="`查看${compareResult.other.name}内容`"
            @click="viewComparedContent(compareResult.other)"
          >
            查看该版本内容
          </el-button>
        </div>
      </div>

      <section aria-label="模块与条目差异" class="mb-4">
        <h3 class="mb-2 text-sm font-semibold text-slate-700">模块与条目差异</h3>
        <div
          v-for="module in changedModules"
          :key="module.type"
          class="mb-3 rounded-xl border border-slate-200 p-3"
          :data-testid="`compare-module-${module.type}`"
        >
          <p class="flex flex-wrap items-center gap-2 font-medium text-slate-900">
            <span>{{ module.title }}</span>
            <el-tag size="small" :type="COMPARE_TAG_TYPES[module.status]">{{ COMPARE_LABELS[module.status] }}</el-tag>
          </p>
          <div class="mt-2 grid gap-2 text-xs font-medium text-slate-500 sm:grid-cols-2">
            <span>当前版本</span>
            <span>对照版本</span>
          </div>
          <div
            v-for="(entry, index) in changedEntries(module)"
            :key="index"
            class="mt-2 rounded-lg border border-slate-100 bg-slate-50 p-2"
            :data-testid="`compare-entry-${entry.status}`"
          >
            <el-tag size="small" :type="COMPARE_TAG_TYPES[entry.status]">{{ COMPARE_LABELS[entry.status] }}</el-tag>
            <div class="mt-1 grid gap-2 sm:grid-cols-2">
              <p class="whitespace-pre-wrap text-sm text-slate-700">{{ entry.base_text ?? '—' }}</p>
              <p class="whitespace-pre-wrap text-sm text-slate-700">{{ entry.other_text ?? '—' }}</p>
            </div>
          </div>
        </div>
        <p v-if="!changedModules.length" class="text-sm text-slate-600">两个版本的模块与条目没有差异。</p>
        <p v-else class="text-xs text-slate-500">{{ unchangedModuleCount }} 个模块无差异。</p>
      </section>

      <section aria-label="原始简历文本差异">
        <h3 class="mb-2 text-sm font-semibold text-slate-700">原始简历文本差异</h3>
        <p v-if="!compareResult.raw_text.changed" class="text-sm text-slate-600">原始文本无差异。</p>
        <div v-else class="overflow-x-auto rounded-xl border border-slate-200" data-testid="compare-raw-diff">
          <p
            v-for="(row, index) in rawDiffRows"
            :key="index"
            class="px-3 py-0.5 font-mono text-xs"
            :class="
              row.op === 'delete'
                ? 'bg-rose-50 text-rose-700'
                : row.op === 'insert'
                  ? 'bg-emerald-50 text-emerald-700'
                  : 'text-slate-600'
            "
            :data-testid="`compare-raw-${row.op}`"
          >
            <span class="select-none">{{ row.op === 'equal' ? ' ' : row.op === 'delete' ? '-' : '+' }}</span>{{ row.line }}
          </p>
        </div>
      </section>
    </template>
    <template #footer>
      <el-button data-testid="close-compare" @click="compareOpen = false">关闭</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="runningOpen" title="运行中任务" width="min(560px, 94vw)" :close-on-click-modal="false">
    <p class="mb-3 text-sm text-slate-600">全局运行数量与所属版本；任务完成后仍归属创建时的版本。</p>
    <ul v-if="versionsStore.runningTasks.length" class="space-y-2" aria-label="跨版本运行任务列表">
      <li v-for="task in versionsStore.runningTasks" :key="task.task_id" class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3">
        <div>
          <p class="text-sm font-medium text-slate-900">{{ TASK_TYPE_LABELS[task.task_type] ?? task.task_type }} · {{ task.status === 'created' ? '等待开始' : '运行中' }}</p>
          <p class="text-xs text-slate-500">所属版本：{{ task.resume_name ?? '未知版本' }}</p>
        </div>
        <el-button size="small" aria-label="查看任务所属版本" @click="viewRunningVersion(task.resume_id)">查看</el-button>
      </li>
    </ul>
    <p v-else class="rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">当前没有运行中的生成任务。</p>
    <template #footer>
      <el-button @click="runningOpen = false">关闭</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="impactOpen" title="确认删除简历版本" width="min(520px, 94vw)" :close-on-click-modal="false">
    <div v-if="impactLoading" class="py-6 text-center text-sm text-slate-500">正在读取删除影响…</div>
    <p v-else-if="impactError" role="alert" class="text-sm text-rose-600">{{ impactError }}</p>
    <template v-else-if="impact">
      <p class="leading-6 text-slate-700">
        即将永久删除版本“<strong>{{ impact.version.name }}</strong>”，以及与它关联的以下数据（不可在应用内恢复）：
      </p>
      <ul class="mt-3 list-disc space-y-1 pl-6 text-sm text-slate-700" aria-label="将一并删除的数据">
        <li>优化记录：{{ impact.optimization_records }} 条</li>
        <li>诊断记录：{{ impact.diagnosis_records }} 条</li>
        <li>匹配记录：{{ impact.matching_records ?? 0 }} 条</li>
        <li>生成任务：{{ impact.tasks }} 个（含输入快照 {{ impact.input_snapshots }} 份）</li>
        <li>其中运行中任务：{{ impact.running_tasks }} 个（将先取消并清除部分输出）</li>
        <li>修改历史：{{ impact.edit_history ?? 0 }} 条</li>
      </ul>
      <p v-if="impact.is_last" role="alert" class="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
        这是最后一份简历版本，普通删除不允许删空；如需清空全部数据请使用「清空全部数据」。
      </p>
      <p v-else class="mt-3 text-sm text-slate-500">其他版本的数据和任务不受影响。</p>
    </template>
    <template #footer>
      <el-button @click="impactOpen = false">取消</el-button>
      <el-button v-if="impact && !impact.is_last" type="danger" data-testid="confirm-delete-version" @click="confirmDeleteVersion">确认删除</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="targetsOpen" title="岗位目标" width="min(760px, 94vw)" :close-on-click-modal="false">
    <p class="mb-1 text-sm text-slate-600">
      当前版本：{{ targetVersionName }}。同一版本可保存多个岗位目标；选择只用于后续操作（如自我评价优化预填），不设全局当前目标。
    </p>
    <p class="mb-3 text-xs text-slate-500">职位名称留空时自动取 JD 第一行非空内容；编辑自动保存。</p>
    <p v-if="targetActionError" role="alert" class="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">{{ targetActionError }}</p>
    <p v-if="jobTargetsStore.error && !targetActionError" role="alert" class="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">{{ jobTargetsStore.error }}</p>

    <form class="mb-4 space-y-3 rounded-xl bg-slate-50 p-3" aria-label="新建岗位目标" @submit.prevent="submitCreateTarget">
      <div>
        <label for="new-target-jd" class="mb-1 block text-sm font-medium text-slate-700">JD（职位描述，必填）</label>
        <el-input
          id="new-target-jd"
          v-model="targetCreateForm.jd"
          type="textarea"
          :rows="4"
          placeholder="粘贴职位描述；第一行非空内容将作为默认职位名称"
          aria-label="新建岗位目标 JD"
          data-testid="new-target-jd"
        />
      </div>
      <div class="grid gap-3 sm:grid-cols-2">
        <div>
          <label for="new-target-name" class="mb-1 block text-sm font-medium text-slate-700">职位名称（留空取 JD 第一行）</label>
          <el-input id="new-target-name" v-model="targetCreateForm.position_name" placeholder="可留空" aria-label="新建岗位目标职位名称" data-testid="new-target-name" />
        </div>
        <div>
          <label for="new-target-company" class="mb-1 block text-sm font-medium text-slate-700">招聘公司（可选）</label>
          <el-input id="new-target-company" v-model="targetCreateForm.company" placeholder="可留空" aria-label="新建岗位目标公司" data-testid="new-target-company" />
        </div>
      </div>
      <div class="flex items-center justify-between gap-2">
        <p v-if="targetCreateError" role="alert" class="text-sm text-rose-600">{{ targetCreateError }}</p>
        <el-button type="primary" data-testid="create-target-button" native-type="submit">新建岗位目标</el-button>
      </div>
    </form>

    <ul class="space-y-3" aria-label="岗位目标列表">
      <li
        v-for="target in jobTargetsStore.targets"
        :key="target.id"
        class="rounded-xl border p-3"
        :class="jobTargetsStore.selectedTargetId === target.id ? 'border-teal-500 bg-teal-50' : 'border-slate-200'"
        :data-testid="`job-target-item-${target.id}`"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="min-w-0">
            <p class="flex flex-wrap items-center gap-2 font-semibold text-slate-900">
              <span>{{ target.position_name }}</span>
              <el-tag v-if="jobTargetsStore.selectedTargetId === target.id" size="small" type="success" effect="dark">已选择</el-tag>
            </p>
            <p class="mt-1 text-sm text-slate-600">{{ targetSummary(target) }}</p>
            <p class="mt-0.5 truncate text-xs text-slate-400">JD：{{ targetJdPreview(target) }}</p>
          </div>
          <div class="flex flex-wrap gap-2">
            <el-button
              size="small"
              :type="jobTargetsStore.selectedTargetId === target.id ? 'warning' : 'primary'"
              plain
              :aria-label="jobTargetsStore.selectedTargetId === target.id ? `取消选择${target.position_name}` : `选择${target.position_name}`"
              :data-testid="`select-target-${target.id}`"
              @click="toggleSelectTarget(target)"
            >
              {{ jobTargetsStore.selectedTargetId === target.id ? '取消选择' : '选择' }}
            </el-button>
            <el-button size="small" :aria-label="`编辑${target.position_name}`" :data-testid="`edit-target-${target.id}`" @click="beginEditTarget(target)">编辑</el-button>
            <el-button size="small" type="danger" plain :aria-label="`删除${target.position_name}`" :data-testid="`delete-target-${target.id}`" @click="beginDeleteTarget(target)">删除</el-button>
          </div>
        </div>

        <form
          v-if="targetEditingId === target.id"
          class="mt-3 space-y-3 rounded-lg bg-white p-3"
          :aria-label="`编辑${target.position_name}`"
          @submit.prevent="queueTargetSave"
        >
          <div class="grid gap-3 sm:grid-cols-2">
            <div>
              <label class="mb-1 block text-xs font-medium text-slate-600" :for="`target-name-${target.id}`">职位名称</label>
              <el-input
                :id="`target-name-${target.id}`"
                v-model="targetEditForm.position_name"
                aria-label="职位名称"
                :data-testid="`target-name-input-${target.id}`"
                @input="queueTargetSave"
              />
            </div>
            <div>
              <label class="mb-1 block text-xs font-medium text-slate-600" :for="`target-company-${target.id}`">招聘公司</label>
              <el-input
                :id="`target-company-${target.id}`"
                v-model="targetEditForm.company"
                placeholder="可留空"
                aria-label="招聘公司"
                :data-testid="`target-company-input-${target.id}`"
                @input="queueTargetSave"
              />
            </div>
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-slate-600" :for="`target-jd-${target.id}`">JD（必填）</label>
            <el-input
              :id="`target-jd-${target.id}`"
              v-model="targetEditForm.jd"
              type="textarea"
              :rows="4"
              aria-label="JD"
              :data-testid="`target-jd-input-${target.id}`"
              @input="queueTargetSave"
            />
          </div>
          <div class="flex items-center justify-between gap-2">
            <span role="status" class="text-xs" :class="jobTargetsStore.saveStatus === 'failed' ? 'text-rose-600' : 'text-slate-500'">
              {{ targetStatusText }}
            </span>
            <el-button size="small" @click="cancelEditTarget">完成编辑</el-button>
          </div>
        </form>
      </li>
      <li v-if="!jobTargetsStore.loading && !jobTargetsStore.targets.length" class="rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
        当前版本尚无岗位目标。粘贴 JD 新建后即可选择用于后续操作。
      </li>
    </ul>
    <template #footer>
      <el-button @click="targetsOpen = false">关闭</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="targetImpactOpen" title="确认删除岗位目标" width="min(520px, 94vw)" :close-on-click-modal="false">
    <div v-if="targetImpactLoading" class="py-6 text-center text-sm text-slate-500">正在读取删除影响…</div>
    <p v-else-if="targetImpactError" role="alert" class="text-sm text-rose-600">{{ targetImpactError }}</p>
    <template v-else-if="targetImpact">
      <p class="leading-6 text-slate-700">
        即将永久删除岗位目标“<strong>{{ targetImpact.target.position_name }}</strong>”，以及与它关联的以下数据（不可在应用内恢复）：
      </p>
      <ul class="mt-3 list-disc space-y-1 pl-6 text-sm text-slate-700" aria-label="将一并删除的数据">
        <li>绑定该目标的生成任务：{{ targetImpact.tasks }} 个</li>
        <li>其中运行中任务：{{ targetImpact.running_tasks }} 个（将先取消并清除部分输出）</li>
        <li v-for="(count, table) in targetImpact.bound_records" :key="table">{{ table }}：{{ count }} 条</li>
        <li v-if="!targetImpact.tasks && !Object.keys(targetImpact.bound_records).length">暂无绑定的记录或任务（匹配与定向优化记录将在对应功能上线后一并清理）</li>
      </ul>
      <p class="mt-3 text-sm text-slate-500">其他岗位目标、简历内容与版本不受影响。</p>
    </template>
    <template #footer>
      <el-button @click="targetImpactOpen = false">取消</el-button>
      <el-button v-if="targetImpact && !targetImpactLoading" type="danger" data-testid="confirm-delete-target" @click="confirmDeleteTarget">确认删除</el-button>
    </template>
  </el-dialog>
</template>
