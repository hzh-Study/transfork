<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import { useResumeVersionsStore } from '../stores/resumeVersions'
import type {
  CompareModule,
  CompareStatus,
  ResumeVersion,
  ResumeVersionCompare,
  ResumeVersionImpact,
} from '../domain/resume-versions-api'

const versionsStore = useResumeVersionsStore()
const router = useRouter()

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

const JOB_CATEGORIES = ['通用', '前端开发', '后端开发', '产品经理', '运营', '设计', '市场', '人事行政']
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

function cancelEdit() {
  editingId.value = null
  versionsStore.metaSaveStatus = 'saved'
}

let metaTimer: ReturnType<typeof setTimeout> | undefined
function queueMetadataSave() {
  if (editingId.value === null) return
  versionsStore.metaSaveStatus = 'saving'
  clearTimeout(metaTimer)
  metaTimer = setTimeout(async () => {
    const id = editingId.value
    if (id === null) return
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
</script>

<template>
  <nav aria-label="主要导航" class="border-b border-slate-200 bg-white">
    <div class="mx-auto flex max-w-6xl flex-wrap items-center gap-2 px-5 py-3 sm:px-8">
      <RouterLink to="/" class="rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100">简历</RouterLink>
      <RouterLink to="/diagnosis" class="rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100">全文诊断</RouterLink>
      <RouterLink to="/results" class="rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100">结果记录</RouterLink>
      <RouterLink to="/settings/models" class="rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100">模型配置</RouterLink>
      <div class="ml-auto flex items-center gap-2">
        <el-badge :value="versionsStore.runningTasks.length" :hidden="versionsStore.runningTasks.length === 0" :max="99">
          <el-button size="small" aria-label="查看跨版本运行任务" data-testid="running-tasks-button" @click="openRunning">
            运行中任务
          </el-button>
        </el-badge>
        <el-button
          size="small"
          aria-label="打开简历版本管理"
          data-testid="versions-button"
          @click="openVersions"
        >
          当前版本：{{ selectedName }}
        </el-button>
      </div>
    </div>
    <p v-if="versionsStore.error" role="alert" class="mx-auto max-w-6xl px-5 pb-2 text-xs text-rose-600 sm:px-8">
      {{ versionsStore.error }}
    </p>
  </nav>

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
</template>
