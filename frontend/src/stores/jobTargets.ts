import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  createJobTarget,
  deleteJobTarget,
  getJobTargetDeletionImpact,
  listJobTargets,
  updateJobTarget,
} from '../domain/job-targets-api'
import type { JobTarget, JobTargetImpact } from '../domain/job-targets-api'

export type TargetSaveStatus = 'saved' | 'saving' | 'failed'

/** 本地持久化的「已选目标」键：按简历版本分键，不设服务端全局当前目标。 */
const SELECTION_STORAGE_KEY = 'offresume_job_target_selection'

function readSelectionMap(): Record<string, number> {
  try {
    const raw = window.localStorage.getItem(SELECTION_STORAGE_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : {}
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, number>) : {}
  } catch {
    return {}
  }
}

function writeSelectionMap(map: Record<string, number>): void {
  try {
    window.localStorage.setItem(SELECTION_STORAGE_KEY, JSON.stringify(map))
  } catch {
    /* 本地存储不可用时选择仅保留在内存，不影响核心功能 */
  }
}

export const useJobTargetsStore = defineStore('jobTargets', () => {
  const targets = ref<JobTarget[]>([])
  const loadedVersionId = ref<number | null>(null)
  const loading = ref(false)
  const error = ref('')
  const saveStatus = ref<TargetSaveStatus>('saved')
  const selectedTargetId = ref<number | null>(null)

  const selectedTarget = computed(() => targets.value.find((target) => target.id === selectedTargetId.value) ?? null)

  function persistSelection() {
    if (loadedVersionId.value === null) return
    const map = readSelectionMap()
    if (selectedTargetId.value === null) {
      delete map[String(loadedVersionId.value)]
    } else {
      map[String(loadedVersionId.value)] = selectedTargetId.value
    }
    writeSelectionMap(map)
  }

  function restoreSelection(versionId: number) {
    const stored = readSelectionMap()[String(versionId)] ?? null
    // 选择必须仍指向该版本的已保存目标；否则视为未选择（显式挑选语义）
    selectedTargetId.value = targets.value.some((target) => target.id === stored) ? stored : null
  }

  /** 载入指定简历版本的岗位目标并恢复其本地已选目标（跨重启可见）。 */
  async function load(versionId: number) {
    loading.value = true
    error.value = ''
    try {
      targets.value = await listJobTargets(versionId)
      loadedVersionId.value = versionId
      restoreSelection(versionId)
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '读取岗位目标失败。'
      targets.value = []
      loadedVersionId.value = versionId
      selectedTargetId.value = null
    } finally {
      loading.value = false
    }
  }

  async function create(payload: { jd: string; position_name?: string; company?: string | null }) {
    error.value = ''
    if (loadedVersionId.value === null) throw new Error('尚未载入简历版本。')
    try {
      const target = await createJobTarget(loadedVersionId.value, payload)
      targets.value = [target, ...targets.value]
      // 首个目标自动成为本版本的已选目标（仅本地预填便利，不构成全局当前目标）
      if (selectedTargetId.value === null) {
        selectedTargetId.value = target.id
        persistSelection()
      }
      return target
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '新建岗位目标失败。'
      throw cause
    }
  }

  /** 编辑自动保存：状态经 saveStatus 暴露给 UI（与版本元数据自动保存同款）。 */
  async function update(
    targetId: number,
    payload: { position_name?: string | null; jd?: string; company?: string | null },
  ) {
    saveStatus.value = 'saving'
    try {
      const target = await updateJobTarget(targetId, payload)
      targets.value = targets.value
        .map((item) => (item.id === target.id ? target : item))
        .sort((a, b) => (a.updated_at < b.updated_at ? 1 : a.updated_at > b.updated_at ? -1 : b.id - a.id))
      saveStatus.value = 'saved'
      error.value = ''
      return target
    } catch (cause) {
      saveStatus.value = 'failed'
      error.value = cause instanceof Error ? cause.message : '岗位目标保存失败。'
      throw cause
    }
  }

  /** 显式选择一个已保存目标（后续操作使用；再次点击可取消选择）。 */
  function select(targetId: number | null) {
    selectedTargetId.value = targetId
    persistSelection()
  }

  async function fetchDeletionImpact(targetId: number): Promise<JobTargetImpact> {
    return getJobTargetDeletionImpact(targetId)
  }

  async function remove(targetId: number) {
    error.value = ''
    try {
      const result = await deleteJobTarget(targetId)
      targets.value = targets.value.filter((target) => target.id !== targetId)
      if (selectedTargetId.value === targetId) {
        selectedTargetId.value = null
        persistSelection()
      }
      return result
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '删除岗位目标失败。'
      throw cause
    }
  }

  return {
    targets,
    loadedVersionId,
    loading,
    error,
    saveStatus,
    selectedTargetId,
    selectedTarget,
    load,
    create,
    update,
    select,
    fetchDeletionImpact,
    remove,
  }
})
