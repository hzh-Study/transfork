import { defineStore } from 'pinia'
import { ref } from 'vue'
import {
  batchCareerEntries,
  confirmCareerCandidate,
  createCareerEntry,
  deleteCareerEntry,
  discardCareerCandidate,
  extractCareerCandidates,
  getCareerEntryDeleteImpact,
  listCareerCandidates,
  listCareerEntries,
  listCareerEntryHistory,
  restoreCareerEntryHistory,
  setCareerEntryStatus,
  updateCareerEntry,
  updateCareerCandidate,
} from '../domain/career-profile-api'
import type {
  CareerBatchResult,
  CareerCandidate,
  CareerCandidatePatch,
  CareerEntry,
  CareerEntryDeleteImpact,
  CareerEntryDuplicateHint,
  CareerEntryFilters,
  CareerEntryHistoryItem,
  CareerEntryPayload,
  CareerEntryStatus,
} from '../domain/career-profile-api'

export const useCareerProfileStore = defineStore('careerProfile', () => {
  const entries = ref<CareerEntry[]>([])
  const loading = ref(false)
  const error = ref('')
  const filters = ref<CareerEntryFilters>({})

  // 简历提取候选批次（工单 05）：未确认候选只存在于此，不进 entries
  const candidates = ref<CareerCandidate[]>([])
  const extractLoading = ref(false)
  const extractResumeName = ref('')

  async function load(next: CareerEntryFilters = filters.value) {
    loading.value = true
    error.value = ''
    filters.value = next
    try {
      entries.value = await listCareerEntries(next)
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '读取职业档案失败。'
      entries.value = []
    } finally {
      loading.value = false
    }
  }

  async function loadCandidates() {
    error.value = ''
    try {
      candidates.value = await listCareerCandidates()
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '读取提取候选失败。'
      candidates.value = []
    }
  }

  /** 从当前有效结构化简历与未识别内容本地提取候选（重置候选批次）。 */
  async function extract() {
    extractLoading.value = true
    error.value = ''
    try {
      const result = await extractCareerCandidates()
      candidates.value = result.candidates
      extractResumeName.value = result.resume_name
      return result
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '提取候选失败。'
      throw cause
    } finally {
      extractLoading.value = false
    }
  }

  async function patchCandidate(candidateId: number, payload: CareerCandidatePatch): Promise<CareerCandidate> {
    error.value = ''
    try {
      const candidate = await updateCareerCandidate(candidateId, payload)
      candidates.value = candidates.value.map((item) => (item.id === candidate.id ? candidate : item))
      return candidate
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '保存候选失败。'
      throw cause
    }
  }

  /** 确认候选：落为档案条目（进 entries），候选退出 active 批次。 */
  async function confirmCandidate(candidateId: number): Promise<CareerEntry> {
    error.value = ''
    try {
      const result = await confirmCareerCandidate(candidateId)
      candidates.value = candidates.value.filter((item) => item.id !== candidateId)
      entries.value = [result.entry, ...entries.value]
      return result.entry
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '确认候选失败。'
      throw cause
    }
  }

  async function discardCandidate(candidateId: number) {
    error.value = ''
    try {
      await discardCareerCandidate(candidateId)
      candidates.value = candidates.value.filter((item) => item.id !== candidateId)
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '放弃候选失败。'
      throw cause
    }
  }

  async function create(
    payload: CareerEntryPayload,
  ): Promise<{ entry: CareerEntry; duplicate_hints: CareerEntryDuplicateHint[] }> {
    error.value = ''
    try {
      const result = await createCareerEntry(payload)
      entries.value = [result.entry, ...entries.value]
      return result
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '新建档案条目失败。'
      throw cause
    }
  }

  async function update(entryId: number, payload: CareerEntryPayload) {
    error.value = ''
    try {
      const result = await updateCareerEntry(entryId, payload)
      entries.value = entries.value.map((item) => (item.id === result.entry.id ? result.entry : item))
      return result
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '保存档案条目失败。'
      throw cause
    }
  }

  async function setStatus(entryId: number, status: CareerEntryStatus) {
    error.value = ''
    try {
      const result = await setCareerEntryStatus(entryId, status)
      entries.value = entries.value.map((item) => (item.id === result.entry.id ? result.entry : item))
      return result
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '修改状态失败。'
      throw cause
    }
  }

  async function history(entryId: number): Promise<CareerEntryHistoryItem[]> {
    return listCareerEntryHistory(entryId)
  }

  async function restore(entryId: number, historyId: number): Promise<CareerEntry> {
    error.value = ''
    try {
      const entry = await restoreCareerEntryHistory(entryId, historyId)
      entries.value = entries.value.map((item) => (item.id === entry.id ? entry : item))
      return entry
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '恢复历史状态失败。'
      throw cause
    }
  }

  async function fetchDeleteImpact(entryId: number): Promise<CareerEntryDeleteImpact> {
    return getCareerEntryDeleteImpact(entryId)
  }

  async function remove(entryId: number) {
    error.value = ''
    try {
      const result = await deleteCareerEntry(entryId)
      entries.value = entries.value.filter((item) => item.id !== entryId)
      return result
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '删除档案条目失败。'
      throw cause
    }
  }

  async function batch(payload: {
    action: 'status' | 'add_tags' | 'remove_tags' | 'delete'
    ids: number[]
    status?: CareerEntryStatus
    tags?: string[]
    confirm?: boolean
  }): Promise<CareerBatchResult> {
    error.value = ''
    try {
      const result = await batchCareerEntries(payload)
      if (result.executed) {
        await load()
      }
      return result
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '批量操作失败。'
      throw cause
    }
  }

  return {
    entries,
    loading,
    error,
    filters,
    candidates,
    extractLoading,
    extractResumeName,
    load,
    loadCandidates,
    extract,
    patchCandidate,
    confirmCandidate,
    discardCandidate,
    create,
    update,
    setStatus,
    history,
    restore,
    fetchDeleteImpact,
    remove,
    batch,
  }
})
