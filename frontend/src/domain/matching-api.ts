/** 岗位匹配（工单 08）：预览、任务生命周期与匹配记录列表。 */

export type MatchingInput = {
  resume_id?: number
  raw_revision: number
  structure_revision: number
  config_id: number
  job_target_id: number
  allow_identity_info: boolean
}

export type MatchingDimension = {
  key: string
  name: string
  score: number | null
  basis: string
  jd_evidence: string[]
  resume_evidence: string[]
  status?: 'scored' | 'insufficient'
}

export type MatchedTerm = {
  term: string
  resume_evidence: string
}

export type Matching = {
  dimensions: MatchingDimension[]
  overall_score: number | null
  matched_keywords: MatchedTerm[]
  missing_keywords: string[]
  matched_skills: MatchedTerm[]
  missing_skills: string[]
  missing_requirements: string[]
  disclaimer?: string
}

export type MatchingInputSnapshot = {
  scope: string
  sections: Array<{ type: string; title: string; order: number; entries: string[] }>
  unrecognized_segments: string[]
  allow_identity_info: boolean
  job_target: { id: number; position_name: string; jd: string; company: string | null }
}

export type MatchingPreview = {
  input_snapshot: MatchingInputSnapshot
  service: string
  config_id: number
  config_revision: number
  raw_revision: number
  structure_revision: number
  scope: string
}

export type MatchingTaskRecord = {
  id: string
  type: 'job_matching'
  resume_id: number | null
  job_target_id: number
  raw_revision: number
  structure_revision: number
  input_snapshot: MatchingInputSnapshot
  target_snapshot: { id: number; position_name: string; jd: string; company: string | null }
  matching: Matching
  config_revision: number
}

export type MatchingTask = {
  task_id: string
  status: string
  record: MatchingTaskRecord | null
  error_category?: string | null
  input_snapshot?: MatchingInputSnapshot | null
  service?: string | null
  config_revision: number
}

export type MatchingRecord = {
  id: string
  task_id: string
  type: 'job_matching'
  created_at: string
  resume_id: number | null
  resume_name: string | null
  job_target_id: number
  raw_revision: number
  structure_revision: number
  config_revision: number
  input_snapshot: MatchingInputSnapshot
  target_snapshot: { id: number; position_name: string; jd: string; company: string | null }
  matching: Matching
  input_stale: boolean
  target_stale: boolean
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '匹配任务请求失败。')
  }
  return response.json() as Promise<T>
}

export async function previewMatching(input: MatchingInput): Promise<MatchingPreview> {
  return json(await fetch(`${apiBase}/matching-preview`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  }))
}

export async function createMatchingTask(input: MatchingInput): Promise<MatchingTask> {
  return json(await fetch(`${apiBase}/matching-tasks`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  }))
}

export async function startMatchingTask(taskId: string): Promise<MatchingTask> {
  return json(await fetch(`${apiBase}/matching-tasks/${encodeURIComponent(taskId)}/start`, { method: 'POST' }))
}

export async function getMatchingTask(taskId: string): Promise<MatchingTask> {
  return json(await fetch(`${apiBase}/matching-tasks/${encodeURIComponent(taskId)}`))
}

export function matchingEventsUrl(taskId: string): string {
  return `${apiBase}/matching-tasks/${encodeURIComponent(taskId)}/events`
}

export async function cancelMatchingTask(taskId: string): Promise<MatchingTask> {
  return json(await fetch(`${apiBase}/matching-tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }))
}

export async function retryMatchingTask(taskId: string): Promise<MatchingTask & { retried_from?: string }> {
  return json(await fetch(`${apiBase}/matching-tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' }))
}

export async function listMatchingRecords(jobTargetId?: number): Promise<MatchingRecord[]> {
  const query = jobTargetId === undefined ? '' : `?job_target_id=${jobTargetId}`
  const value = await json<{ records: MatchingRecord[] }>(await fetch(`${apiBase}/matching-records${query}`))
  return value.records
}

export async function getMatchingRecord(recordId: string): Promise<MatchingRecord> {
  const value = await json<{ record: MatchingRecord }>(
    await fetch(`${apiBase}/matching-records/${encodeURIComponent(recordId)}`),
  )
  return value.record
}
