import { defineStore } from 'pinia'
import { ref } from 'vue'
import { applySuggestionActions, listPendingSuggestions } from '../domain/suggestions-api'
import type { PendingSuggestion, SuggestionAction, SuggestionApplyResult, SuggestionState } from '../domain/suggestions-api'
import { useResumeStore } from './resume'

/** 建议确认（工单 04）：读取当前版本建议面，统一提交接受/拒绝/编辑/合并/批量。 */
export const useSuggestionsStore = defineStore('suggestions', () => {
  const suggestions = ref<PendingSuggestion[]>([])
  const versionName = ref('')
  const counts = ref<Record<SuggestionState, number>>({ pending: 0, accepted: 0, rejected: 0, edited: 0 })
  const loading = ref(false)
  const applying = ref(false)
  const error = ref('')
  const success = ref('')

  async function load() {
    loading.value = true
    error.value = ''
    try {
      const payload = await listPendingSuggestions()
      suggestions.value = payload.suggestions
      versionName.value = payload.version?.name ?? ''
      counts.value = payload.counts
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '读取建议失败。'
    } finally {
      loading.value = false
    }
  }

  /** 提交处理动作；写入成功后重载建议面与当前简历（历史由后端一次写入生成一条）。 */
  async function apply(actions: SuggestionAction[]): Promise<SuggestionApplyResult> {
    applying.value = true
    error.value = ''
    success.value = ''
    try {
      const result = await applySuggestionActions(actions)
      success.value = result.wrote
        ? '已写入当前简历版本，并生成一条修改历史。'
        : '已更新建议处理状态；未修改简历，也未生成修改历史。'
      const resumeStore = useResumeStore()
      await Promise.all([load(), resumeStore.load().catch(() => undefined)])
      return result
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : '处理建议失败。'
      // 冲突/失败时刷新视图，保持未完成状态可见（后端事务回滚，状态仍为原值）
      await load().catch(() => undefined)
      // load() 会清空 error，失败信息需在刷新后重新落回，界面才能展示下一步提示
      error.value = message
      throw cause
    } finally {
      applying.value = false
    }
  }

  function clearMessages() {
    error.value = ''
    success.value = ''
  }

  return { suggestions, versionName, counts, loading, applying, error, success, load, apply, clearMessages }
})
