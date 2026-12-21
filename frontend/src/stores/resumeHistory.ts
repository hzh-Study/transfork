import { defineStore } from 'pinia'
import { ref } from 'vue'
import {
  getResumeHistoryEntry,
  listResumeHistory,
  restoreResumeHistoryEntry,
} from '../domain/resume-history-api'
import type { ResumeHistoryEntry, ResumeHistoryEntryDetail } from '../domain/resume-history-api'
import { useResumeStore } from './resume'

/** 修改历史（GLOSSARY「修改历史」）：查看与恢复当前选中简历版本的历史状态。 */
export const useHistoryStore = defineStore('resumeHistory', () => {
  const entries = ref<ResumeHistoryEntry[]>([])
  const loading = ref(false)
  const restoring = ref(false)
  const error = ref('')
  const success = ref('')
  const detail = ref<ResumeHistoryEntryDetail | null>(null)

  async function load() {
    loading.value = true
    error.value = ''
    try {
      const payload = await listResumeHistory()
      entries.value = payload.history
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '读取修改历史失败。'
    } finally {
      loading.value = false
    }
  }

  async function inspect(entryId: number) {
    error.value = ''
    success.value = ''
    try {
      const payload = await getResumeHistoryEntry(entryId)
      detail.value = payload.entry
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '读取历史状态失败。'
      detail.value = null
    }
  }

  function backToList() {
    detail.value = null
  }

  /** 恢复选定历史状态；成功后重载简历与历史列表。 */
  async function restore(entryId: number) {
    const resumeStore = useResumeStore()
    const resume = resumeStore.resume
    if (!resume) {
      error.value = '当前没有已保存的简历，无法恢复历史状态。'
      throw new Error(error.value)
    }
    restoring.value = true
    error.value = ''
    success.value = ''
    try {
      await restoreResumeHistoryEntry(entryId, resume.rawRevision ?? 1, resume.structureRevision ?? 0)
      detail.value = null
      await resumeStore.load()
      await load()
      success.value = '已恢复选定历史状态；恢复本身已记入修改历史。'
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '恢复历史状态失败。'
      // 409（版本冲突/过期）时刷新本地视图，避免继续基于旧版本操作
      await resumeStore.load().catch(() => undefined)
      await load().catch(() => undefined)
      throw cause
    } finally {
      restoring.value = false
    }
  }

  function clearMessages() {
    error.value = ''
    success.value = ''
    detail.value = null
  }

  return { entries, loading, restoring, error, success, detail, load, inspect, backToList, restore, clearMessages }
})
