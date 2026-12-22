import { defineStore } from 'pinia'
import { ref } from 'vue'
import {
  batchCareerEntries,
  createCareerEntry,
  deleteCareerEntry,
  getCareerEntryDeleteImpact,
  listCareerEntries,
  listCareerEntryHistory,
  restoreCareerEntryHistory,
  setCareerEntryStatus,
  updateCareerEntry,
} from '../domain/career-profile-api'
import type {
  CareerBatchResult,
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
    load,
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
