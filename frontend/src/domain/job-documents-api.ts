/** 求职配套文档（工单 09）：预览、任务生命周期、记录编辑/历史/复制/标记与导出。 */

import type {
  ModelServiceView,
  TaskGenerationParams,
  TaskPreviewView,
  TemplateSnapshot,
} from './generation-task-types'

export type JobDocType = 'cover_letter' | 'application_email' | 'hr_message' | 'self_intro'

export type JobDocumentScenario = {
  tone?: string | null
  salutation?: string | null
  email_subject?: string | null
  channel?: string | null
  intro_duration?: '1min' | '3min' | null
}

export type JobDocumentInput = {
  doc_type: JobDocType
  title: string
  purpose?: string | null
  raw_revision: number
  structure_revision: number
  config_id: number
  include_resume?: boolean
  resume_id?: number | null
  job_target_id?: number | null
  career_entry_ids?: number[]
  identity_field_ids?: number[]
  allow_identity_ids?: number[]
  tone?: string | null
  salutation?: string | null
  email_subject?: string | null
  channel?: string | null
  intro_duration?: '1min' | '3min' | null
  user_context?: string | null
  /** 一次任务最多一个模板（工单 11 AC2）；创建时钉入内容快照 */
  template_id?: number | null
}

export type JobDocumentIdentityFilter = {
  released: number[]
  filtered: number[]
}

export type JobDocumentSnapshot = {
  scope: string
  doc_type: JobDocType
  title: string
  purpose?: string | null
  scenario: JobDocumentScenario
  outbound_text: string
  identity_filter: JobDocumentIdentityFilter
  user_context?: string | null
  resume?: { id: number; name: string; raw_revision: number; structure_revision: number } | null
  career_entries?: Array<{ id: number; title?: string | null; body?: string | null }>
  job_target?: { id: number; position_name?: string | null; company?: string | null; jd?: string } | null
  identity_fields?: Array<{ field_id: number; kind: string; label: string; value: string }>
}

export type JobDocumentPreview = {
  input_snapshot: JobDocumentSnapshot
  /** 工单 11 AC4：始终展示配置名称、Base URL 与模型名称 */
  service: ModelServiceView
  config_id: number
  config_revision: number
  /** 工单 11 AC3：生成参数、模板快照与事实约束摘要随预览一并展示 */
  params: TaskGenerationParams
  template: TemplateSnapshot | null
  fact_constraints: string[]
  raw_revision: number | null
  structure_revision: number | null
  scope: string
  identity_filter: JobDocumentIdentityFilter
}

export type JobDocumentMarker = {
  id: string
  quote: string
  reason: string
  state: 'pending' | 'confirmed'
  decided_at?: string | null
}

export type JobDocumentRecord = {
  id: string
  task_id: string | null
  type: 'job_document'
  doc_type: JobDocType
  doc_type_label: string
  title: string
  purpose?: string | null
  created_at: string
  updated_at: string
  resume_id: number | null
  resume_name: string | null
  raw_revision: number | null
  structure_revision: number | null
  target_snapshot: { id: number; position_name?: string | null; company?: string | null; jd?: string } | null
  input_stale: boolean
  target_stale: boolean
  content: string
  markers: JobDocumentMarker[]
  current_history_id: number | null
  input_snapshot?: JobDocumentSnapshot
  raw_output?: string
  operation_params?: Record<string, unknown>
}

export type JobDocumentHistoryEntry = {
  id: number
  summary: string
  created_at: string
  is_current: boolean
  state: { content: string; title: string; purpose?: string | null }
}

export type JobDocumentTask = {
  task_id: string
  status: string
  record: (JobDocumentRecord & { input_snapshot: JobDocumentSnapshot }) | null
  error_category?: string | null
  input_snapshot?: JobDocumentSnapshot | null
  service?: ModelServiceView | null
  params?: TaskGenerationParams | null
  config_revision: number
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response, fallback: string): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? fallback)
  }
  return response.json() as Promise<T>
}

export async function previewJobDocument(input: JobDocumentInput): Promise<JobDocumentPreview> {
  return json(
    await fetch(`${apiBase}/job-documents/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }),
    '无法读取求职文档发送预览。',
  )
}

export async function createJobDocumentTask(input: JobDocumentInput): Promise<JobDocumentTask> {
  return json(
    await fetch(`${apiBase}/job-documents/tasks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }),
    '无法创建求职文档任务。',
  )
}

export async function startJobDocumentTask(taskId: string): Promise<JobDocumentTask> {
  return json(
    await fetch(`${apiBase}/job-documents/tasks/${encodeURIComponent(taskId)}/start`, { method: 'POST' }),
    '无法启动求职文档任务。',
  )
}

export async function getJobDocumentTask(taskId: string): Promise<JobDocumentTask> {
  return json(
    await fetch(`${apiBase}/job-documents/tasks/${encodeURIComponent(taskId)}`),
    '无法读取求职文档任务。',
  )
}

export function jobDocumentEventsUrl(taskId: string): string {
  return `${apiBase}/job-documents/tasks/${encodeURIComponent(taskId)}/events`
}

export async function cancelJobDocumentTask(taskId: string): Promise<JobDocumentTask> {
  return json(
    await fetch(`${apiBase}/job-documents/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }),
    '取消求职文档任务失败。',
  )
}

export async function retryJobDocumentTask(
  taskId: string,
): Promise<JobDocumentTask & { retried_from?: string; preview?: TaskPreviewView }> {
  return json(
    await fetch(`${apiBase}/job-documents/tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' }),
    '无法重试求职文档任务。',
  )
}

export type JobDocumentListItem = JobDocumentRecord

export async function listJobDocuments(filter?: { doc_type?: JobDocType; job_target_id?: number }): Promise<JobDocumentListItem[]> {
  const params = new URLSearchParams()
  if (filter?.doc_type) params.set('doc_type', filter.doc_type)
  if (filter?.job_target_id !== undefined) params.set('job_target_id', String(filter.job_target_id))
  const query = params.toString()
  const value = await json<{ records: JobDocumentListItem[] }>(
    await fetch(`${apiBase}/job-documents${query ? `?${query}` : ''}`),
    '无法读取求职文档列表。',
  )
  return value.records
}

export async function getJobDocument(
  documentId: string,
): Promise<{ record: JobDocumentRecord; history: JobDocumentHistoryEntry[] }> {
  return json(
    await fetch(`${apiBase}/job-documents/${encodeURIComponent(documentId)}`),
    '无法读取求职文档详情。',
  )
}

export async function updateJobDocument(
  documentId: string,
  payload: { content?: string; title?: string; purpose?: string | null },
): Promise<{ record: JobDocumentRecord; history: JobDocumentHistoryEntry[] }> {
  return json(
    await fetch(`${apiBase}/job-documents/${encodeURIComponent(documentId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
    '保存求职文档修改失败。',
  )
}

export async function restoreJobDocumentHistory(
  documentId: string,
  historyId: number,
): Promise<{ record: JobDocumentRecord; history: JobDocumentHistoryEntry[] }> {
  return json(
    await fetch(
      `${apiBase}/job-documents/${encodeURIComponent(documentId)}/history/${historyId}/restore`,
      { method: 'POST' },
    ),
    '恢复历史版本失败。',
  )
}

export async function duplicateJobDocument(documentId: string): Promise<{ record: JobDocumentRecord }> {
  return json(
    await fetch(`${apiBase}/job-documents/${encodeURIComponent(documentId)}/duplicate`, { method: 'POST' }),
    '复制求职文档失败。',
  )
}

export async function updateJobDocumentMarker(
  documentId: string,
  markerId: string,
  state: 'pending' | 'confirmed',
): Promise<{ record: JobDocumentRecord }> {
  return json(
    await fetch(`${apiBase}/job-documents/${encodeURIComponent(documentId)}/markers/${encodeURIComponent(markerId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ state }),
    }),
    '处理需核实标记失败。',
  )
}

export async function deleteJobDocument(documentId: string): Promise<{ deleted: boolean }> {
  return json(
    await fetch(`${apiBase}/job-documents/${encodeURIComponent(documentId)}`, { method: 'DELETE' }),
    '删除求职文档失败。',
  )
}

export type JobDocumentExportFormat = 'txt' | 'md' | 'pdf' | 'docx'

/** 请求后端导出选定求职文档；失败时抛出后端 detail 文案。 */
export async function fetchJobDocumentExport(payload: {
  record_id: string
  format: JobDocumentExportFormat
}): Promise<Blob> {
  const response = await fetch(`${apiBase}/exports/job-document`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '导出失败。')
  }
  return response.blob()
}
