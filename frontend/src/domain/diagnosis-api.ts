export type DiagnosisInput = {
  resume_id?: number
  raw_revision: number
  structure_revision: number
  config_id: number
  allow_identity_info: boolean
}

export type DiagnosisDimension = {
  key: string
  name: string
  score: number | null
  evidence: string[]
  basis: string
  status?: 'scored' | 'insufficient'
}

export type DiagnosisIssue = {
  priority: 'high' | 'medium' | 'low'
  location: string
  problem: string
  reason: string
  suggestion: string
}

export type Diagnosis = {
  dimensions: DiagnosisDimension[]
  overall_score: number | null
  issues: DiagnosisIssue[]
  disclaimer?: string
  overall_explanation?: string
}

export type DiagnosisInputSnapshot = {
  scope: string
  sections: Array<{ type: string; title: string; order: number; entries: string[] }>
  unrecognized_segments: string[]
  allow_identity_info: boolean
}

export type DiagnosisTask = {
  task_id: string
  status: string
  input_snapshot?: DiagnosisInputSnapshot
  service?: string
  config_revision?: number
  error_category?: string | null
  record?: {
    id: string
    type: string
    raw_revision: number
    structure_revision: number
    input_snapshot?: DiagnosisInputSnapshot
    diagnosis: Diagnosis
    config_revision: number
  } | null
}

export type DiagnosisRecord = DiagnosisTask['record'] & { task_id?: string }

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '诊断任务请求失败。')
  }
  return response.json() as Promise<T>
}

export async function createDiagnosisTask(input: DiagnosisInput): Promise<DiagnosisTask> {
  return json(await fetch(`${apiBase}/diagnosis-tasks`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }))
}

export async function previewDiagnosis(input: DiagnosisInput): Promise<{ input_snapshot: DiagnosisInputSnapshot; service: string; config_revision: number; raw_revision: number; structure_revision: number }> {
  return json(await fetch(`${apiBase}/diagnosis-preview`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }))
}

export async function retryDiagnosisTask(taskId: string): Promise<DiagnosisTask> {
  return json(await fetch(`${apiBase}/diagnosis-tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' }))
}

export async function getDiagnosisTask(taskId: string): Promise<DiagnosisTask> {
  return json(await fetch(`${apiBase}/diagnosis-tasks/${encodeURIComponent(taskId)}`))
}

export async function getCurrentResumeSnapshot(): Promise<{ resume: DiagnosisPreviewResume | null }> {
  return json(await fetch(`${apiBase}/resume/current`))
}

export type DiagnosisPreviewResume = {
  rawRevision: number
  structureRevision: number
  parsedFromRawRevision: number
  isStale: boolean
  parseStatus?: string
  sections: Array<{ type: string; title: string; order: number; entries: string[] }>
  unrecognizedSegments: string[]
}

export async function startDiagnosisTask(taskId: string): Promise<DiagnosisTask> {
  return json(await fetch(`${apiBase}/diagnosis-tasks/${encodeURIComponent(taskId)}/start`, { method: 'POST' }))
}

export function diagnosisEventsUrl(taskId: string): string {
  return `${apiBase}/diagnosis-tasks/${encodeURIComponent(taskId)}/events`
}

export async function cancelDiagnosisTask(taskId: string): Promise<DiagnosisTask> {
  return json(await fetch(`${apiBase}/diagnosis-tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }))
}

export async function listDiagnosisRecords(): Promise<DiagnosisRecord[]> {
  const result = await json<{ records: DiagnosisRecord[] }>(await fetch(`${apiBase}/diagnosis-records`))
  return result.records
}