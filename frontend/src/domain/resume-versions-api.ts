export type ResumeVersion = {
  id: number
  name: string
  job_category: string | null
  target_role: string | null
  industry: string | null
  company: string | null
  is_selected: boolean
  is_blank: boolean
  is_stale: boolean
  created_at: string
  updated_at: string
}

export type ResumeVersionList = {
  versions: ResumeVersion[]
  selected_id: number | null
}

export type ResumeVersionImpact = {
  version: ResumeVersion
  is_last: boolean
  optimization_records: number
  diagnosis_records: number
  tasks: number
  running_tasks: number
  input_snapshots: number
  edit_history?: number
}

export type RunningTask = {
  task_id: string
  task_type: string
  status: string
  resume_id: number | null
  resume_name: string | null
}

/** 差异状态：added=仅对照版本有，removed=仅当前版本有，modified=两边内容不同 */
export type CompareStatus = 'unchanged' | 'modified' | 'added' | 'removed'

export type CompareEntry = {
  status: CompareStatus
  base_text: string | null
  other_text: string | null
}

export type CompareModule = {
  type: string
  title: string
  status: CompareStatus
  entries: CompareEntry[]
}

export type CompareRawOp = {
  op: 'equal' | 'insert' | 'delete'
  lines: string[]
}

export type ComparedVersionMeta = {
  id: number
  name: string
  is_stale: boolean
  is_blank: boolean
}

export type ResumeVersionCompare = {
  base: ComparedVersionMeta
  other: ComparedVersionMeta
  modules: CompareModule[]
  raw_text: { changed: boolean; ops: CompareRawOp[] }
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : '简历版本请求失败。')
  }
  return response.json() as Promise<T>
}

export async function listResumeVersions(): Promise<ResumeVersionList> {
  return json(await fetch(`${apiBase}/resume-versions`))
}

export async function createResumeVersion(payload: {
  name: string
  job_category?: string | null
  target_role?: string | null
  industry?: string | null
  company?: string | null
}): Promise<ResumeVersion> {
  const value = await json<{ version: ResumeVersion }>(
    await fetch(`${apiBase}/resume-versions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return value.version
}

export async function updateResumeVersion(
  versionId: number,
  payload: {
    name?: string | null
    job_category?: string | null
    target_role?: string | null
    industry?: string | null
    company?: string | null
  },
): Promise<ResumeVersion> {
  const value = await json<{ version: ResumeVersion }>(
    await fetch(`${apiBase}/resume-versions/${versionId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return value.version
}

export async function selectResumeVersion(versionId: number): Promise<ResumeVersion> {
  const value = await json<{ version: ResumeVersion }>(
    await fetch(`${apiBase}/resume-versions/${versionId}/select`, { method: 'POST' }),
  )
  return value.version
}

export async function duplicateResumeVersion(versionId: number): Promise<ResumeVersion> {
  const value = await json<{ version: ResumeVersion }>(
    await fetch(`${apiBase}/resume-versions/${versionId}/duplicate`, { method: 'POST' }),
  )
  return value.version
}

export async function getResumeVersionDeletionImpact(versionId: number): Promise<ResumeVersionImpact> {
  return json(await fetch(`${apiBase}/resume-versions/${versionId}/deletion-impact`))
}

export async function deleteResumeVersion(versionId: number): Promise<{ deleted: boolean; selected_id: number | null }> {
  return json(await fetch(`${apiBase}/resume-versions/${versionId}`, { method: 'DELETE' }))
}

export async function listRunningTasks(): Promise<{ tasks: RunningTask[]; count: number }> {
  return json(await fetch(`${apiBase}/running-tasks`))
}

/** 只读比较：当前选中版本与另一版本的模块/条目及原始文本差异。 */
export async function fetchResumeVersionCompare(versionId: number): Promise<ResumeVersionCompare> {
  return json(await fetch(`${apiBase}/resume-versions/${versionId}/compare`))
}
