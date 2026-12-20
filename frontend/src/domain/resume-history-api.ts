import type { ResumeSection, StructuredResume } from './resume'

export type ResumeHistoryEntry = {
  id: number
  resume_id: number
  summary: string
  created_at: string
  structure_revision: number
}

export type ResumeHistoryState = {
  sections: ResumeSection[]
  unrecognizedSegments: string[]
}

export type ResumeHistoryEntryDetail = ResumeHistoryEntry & {
  state: ResumeHistoryState
}

export type HistoryRestoreResult = {
  resume: StructuredResume
  entry: ResumeHistoryEntry
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : '修改历史请求失败。')
  }
  return response.json() as Promise<T>
}

/** 当前选中简历版本的修改历史（新条目在前）。 */
export async function listResumeHistory(): Promise<{ history: ResumeHistoryEntry[] }> {
  return json(await fetch(`${apiBase}/resume/current/history`))
}

/** 单条修改历史的完整结构化状态。 */
export async function getResumeHistoryEntry(entryId: number): Promise<{ entry: ResumeHistoryEntryDetail }> {
  return json(await fetch(`${apiBase}/resume/current/history/${entryId}`))
}

/** 恢复选定历史状态为当前结构化简历（带乐观锁版本）。 */
export async function restoreResumeHistoryEntry(
  entryId: number,
  rawRevision: number,
  structureRevision: number,
): Promise<HistoryRestoreResult> {
  return json(
    await fetch(`${apiBase}/resume/current/history/${entryId}/restore`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ raw_revision: rawRevision, structure_revision: structureRevision }),
    }),
  )
}
