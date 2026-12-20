/** 岗位定向优化（工单 10）：预览、任务生命周期与独立记录列表。 */

import type { MatchingInputSnapshot } from './matching-api'

export type TargetedOptimizationInput = {
  resume_id?: number
  raw_revision: number
  structure_revision: number
  config_id: number
  job_target_id: number
  allow_identity_info: boolean
  /** 缺省用版本默认岗位类别；本次覆盖只固化进任务参数 */
  job_category?: string | null
  /** 缺省中度；本次覆盖只固化进任务参数 */
  strength?: string | null
}

export type TargetSnapshot = {
  id: number
  position_name: string
  jd: string
  company: string | null
}

export type TargetedOutput = {
  resume_text: string
  missing_keywords: string[]
  missing_skills: string[]
}

export type TargetedOptimizationPreview = {
  input_snapshot: MatchingInputSnapshot
  service: string
  config_id: number
  config_revision: number
  raw_revision: number
  structure_revision: number
  scope: string
}

export type TargetedTaskRecord = {
  id: string
  type: 'targeted_optimization'
  resume_id: number | null
  job_target_id: number
  raw_revision: number
  structure_revision: number
  input_snapshot: MatchingInputSnapshot
  target_snapshot: TargetSnapshot
  output: TargetedOutput
  config_revision: number
}

export type TargetedTask = {
  task_id: string
  status: string
  record: TargetedTaskRecord | null
  error_category?: string | null
  input_snapshot?: MatchingInputSnapshot | null
  service?: string | null
  config_revision: number
}

export type TargetedRecord = {
  id: string
  task_id: string
  type: 'targeted_optimization'
  created_at: string
  resume_id: number | null
  resume_name: string | null
  job_target_id: number
  raw_revision: number
  structure_revision: number
  config_revision: number
  input_snapshot: MatchingInputSnapshot
  target_snapshot: TargetSnapshot
  output: TargetedOutput
  suggestion_states: Record<string, { state: string; decided_at?: string | null }>
  suggestions: Array<{
    id: string
    section_type: string
    section_title: string
    entry_index: number
    original_text: string
    proposed_text: string
    state: string
    decided_at?: string | null
    conflict: { blocked: boolean; reason: string | null }
  }>
  input_stale: boolean
  target_stale: boolean
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '岗位定向优化请求失败。')
  }
  return response.json() as Promise<T>
}

export async function previewTargetedOptimization(input: TargetedOptimizationInput): Promise<TargetedOptimizationPreview> {
  return json(
    await fetch(`${apiBase}/targeted-optimization-preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }),
  )
}

export async function createTargetedOptimizationTask(input: TargetedOptimizationInput): Promise<TargetedTask> {
  return json(
    await fetch(`${apiBase}/targeted-optimization-tasks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }),
  )
}

export async function startTargetedOptimizationTask(taskId: string): Promise<TargetedTask> {
  return json(await fetch(`${apiBase}/targeted-optimization-tasks/${encodeURIComponent(taskId)}/start`, { method: 'POST' }))
}

export async function getTargetedOptimizationTask(taskId: string): Promise<TargetedTask> {
  return json(await fetch(`${apiBase}/targeted-optimization-tasks/${encodeURIComponent(taskId)}`))
}

export function targetedOptimizationEventsUrl(taskId: string): string {
  return `${apiBase}/targeted-optimization-tasks/${encodeURIComponent(taskId)}/events`
}

export async function cancelTargetedOptimizationTask(taskId: string): Promise<TargetedTask> {
  return json(await fetch(`${apiBase}/targeted-optimization-tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }))
}

export async function retryTargetedOptimizationTask(taskId: string): Promise<TargetedTask & { retried_from?: string }> {
  return json(await fetch(`${apiBase}/targeted-optimization-tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' }))
}

export async function listTargetedOptimizationRecords(jobTargetId?: number): Promise<TargetedRecord[]> {
  const query = jobTargetId === undefined ? '' : `?job_target_id=${jobTargetId}`
  const value = await json<{ records: TargetedRecord[] }>(await fetch(`${apiBase}/targeted-optimization-records${query}`))
  return value.records
}

export async function getTargetedOptimizationRecord(recordId: string): Promise<TargetedRecord> {
  const value = await json<{ record: TargetedRecord }>(
    await fetch(`${apiBase}/targeted-optimization-records/${encodeURIComponent(recordId)}`),
  )
  return value.record
}
