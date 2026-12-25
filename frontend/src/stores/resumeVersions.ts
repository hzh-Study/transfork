import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import {
  createResumeVersion,
  deleteResumeVersion,
  duplicateResumeVersion,
  fetchResumeVersionCompare,
  getResumeVersionDeletionImpact,
  listResumeVersions,
  listRunningTasks,
  selectResumeVersion,
  updateResumeVersion,
} from '../domain/resume-versions-api'
import type { ResumeVersion, ResumeVersionCompare, ResumeVersionImpact, RunningTask } from '../domain/resume-versions-api'
import { useResumeStore } from './resume'

export type VersionSaveStatus = 'saved' | 'saving' | 'failed'

export const useResumeVersionsStore = defineStore('resumeVersions', () => {
  const versions = ref<ResumeVersion[]>([])
  const selectedId = ref<number | null>(null)
  const loading = ref(false)
  const error = ref('')
  const metaSaveStatus = ref<VersionSaveStatus>('saved')
  const runningTasks = ref<RunningTask[]>([])

  const selected = computed(() => versions.value.find((version) => version.id === selectedId.value) ?? null)

  async function load() {
    loading.value = true
    error.value = ''
    try {
      const payload = await listResumeVersions()
      versions.value = payload.versions
      selectedId.value = payload.selected_id
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '读取简历版本失败。'
    } finally {
      loading.value = false
    }
  }

  async function refreshRunningTasks() {
    try {
      const payload = await listRunningTasks()
      runningTasks.value = payload.tasks
    } catch {
      runningTasks.value = []
    }
  }

  /** 切换当前选中版本：只影响后续操作；同时重载简历内容。 */
  async function select(versionId: number) {
    error.value = ''
    try {
      const resumeStore = useResumeStore()
      await resumeStore.flushStructuredSave()
      const version = await selectResumeVersion(versionId)
      selectedId.value = version.id
      versions.value = versions.value.map((item) => ({ ...item, is_selected: item.id === version.id }))
      await resumeStore.load()
      return version
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '切换简历版本失败。'
      throw cause
    }
  }

  async function create(payload: { name: string; job_category?: string | null; target_role?: string | null; industry?: string | null; company?: string | null }) {
    error.value = ''
    try {
      const version = await createResumeVersion(payload)
      await load()
      const resumeStore = useResumeStore()
      await resumeStore.load()
      return version
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '新建简历版本失败。'
      throw cause
    }
  }

  async function duplicate(versionId: number) {
    error.value = ''
    try {
      const version = await duplicateResumeVersion(versionId)
      await load()
      const resumeStore = useResumeStore()
      await resumeStore.load()
      return version
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '复制简历版本失败。'
      throw cause
    }
  }

  /** 编辑版本元数据（自动保存）；状态经 metaSaveStatus 暴露给 UI。 */
  async function updateMetadata(
    versionId: number,
    payload: {
      name?: string | null
      job_category?: string | null
      target_role?: string | null
      industry?: string | null
      company?: string | null
    },
  ) {
    metaSaveStatus.value = 'saving'
    try {
      const version = await updateResumeVersion(versionId, payload)
      versions.value = versions.value.map((item) => (item.id === version.id ? version : item))
      metaSaveStatus.value = 'saved'
      error.value = ''
      return version
    } catch (cause) {
      metaSaveStatus.value = 'failed'
      error.value = cause instanceof Error ? cause.message : '版本信息保存失败。'
      throw cause
    }
  }

  async function fetchDeletionImpact(versionId: number): Promise<ResumeVersionImpact> {
    return getResumeVersionDeletionImpact(versionId)
  }

  /** 只读比较当前选中版本与另一版本；不产生任何写入。 */
  async function fetchCompare(versionId: number): Promise<ResumeVersionCompare> {
    return fetchResumeVersionCompare(versionId)
  }

  async function remove(versionId: number) {
    error.value = ''
    try {
      const result = await deleteResumeVersion(versionId)
      await load()
      const resumeStore = useResumeStore()
      await resumeStore.load()
      return result
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '删除简历版本失败。'
      throw cause
    }
  }

  return {
    versions,
    selectedId,
    selected,
    loading,
    error,
    metaSaveStatus,
    runningTasks,
    load,
    refreshRunningTasks,
    select,
    create,
    duplicate,
    updateMetadata,
    fetchDeletionImpact,
    fetchCompare,
    remove,
  }
})
