/** 工单 04：确认 AI 优化建议 —— 建议确认面与统一处理写入口。 */

export type SuggestionState = 'pending' | 'accepted' | 'rejected' | 'edited'

export interface PendingSuggestion {
  id: string
  record_id: string
  record_type: string
  record_title: string
  record_created_at: string
  resume_id: number
  structure_revision: number
  section_type: string
  section_title: string
  entry_index: number
  original_text: string
  proposed_text: string
  state: SuggestionState
  decided_at: string | null
  conflict: { blocked: boolean; reason: string | null }
}

export interface SuggestionAction {
  record_id: string
  suggestion_id: string
  action: 'accept' | 'reject' | 'edit'
  /** accept 不带 text 采用建议文本；edit 必带；合并时各条携带同一最终文本 */
  text?: string
}

export interface SuggestionReview {
  version: { id: number; name: string } | null
  suggestions: PendingSuggestion[]
  counts: Record<SuggestionState, number>
}

export interface SuggestionApplyResult {
  wrote: boolean
  states: Record<string, Record<string, SuggestionState>>
  history_added: number
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : '建议确认请求失败。')
  }
  return response.json() as Promise<T>
}

/** 当前选中简历版本的建议确认面（全部优化记录派生的建议、状态与冲突）。 */
export async function listPendingSuggestions(): Promise<SuggestionReview> {
  return json(await fetch(`${apiBase}/suggestions/pending`))
}

/** 逐条接受/拒绝/编辑、合并与批量的统一写入口；一次调用 = 最多一次结构写入。 */
export async function applySuggestionActions(actions: SuggestionAction[]): Promise<SuggestionApplyResult> {
  return json(
    await fetch(`${apiBase}/suggestions/apply`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ actions }),
    }),
  )
}
