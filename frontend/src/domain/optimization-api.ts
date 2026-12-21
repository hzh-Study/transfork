export type OptimizationInput = {
  resume_id?: number
  raw_revision: number
  section_type: string
  entry_index: number
  entry_text: string
  additional_request?: string
  /** 自我评价优化目标岗位：预填岗位目标职位名称；不提供则按通用表达 */
  target_position?: string
  /** 岗位类别覆盖（工单 09）：不提供则用版本默认类别；只作用于该任务 */
  job_category?: string
  /** 优化强度（工单 09）：轻度/中度/深度，不提供则后端取中度 */
  strength?: string
  allow_identity_info: boolean
  config_id: number
}

export type FullResumePolishInput = {
  resume_id?: number
  raw_revision: number
  allow_identity_info: boolean
  /** 岗位类别覆盖（工单 09）：不提供则用版本默认类别；只作用于该任务 */
  job_category?: string
  /** 优化强度（工单 09）：轻度/中度/深度，不提供则后端取中度 */
  strength?: string
  config_id: number
}

export type FullResumePreview = {
  final_text: string
  service: string
  model: string
  scope: string
  unrecognized_segments: string[]
  allow_identity_info: boolean
  raw_revision: number
  config_revision: number
}

export type OptimizationTask = {
  task_id: string
  status: string
  output?: string | null
  error_category?: string | null
  input_snapshot?: Record<string, unknown>
  service?: string
  config_revision?: number
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '优化任务请求失败。')
  }
  return response.json() as Promise<T>
}

export async function createOptimizationTask(input: OptimizationInput): Promise<OptimizationTask> {
  return json(await fetch(`${apiBase}/optimization-tasks`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }))
}

export async function previewFullResumePolish(input: FullResumePolishInput): Promise<FullResumePreview> {
  return json(await fetch(`${apiBase}/resume-polish-preview`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }))
}

export async function createFullResumePolishTask(input: FullResumePolishInput): Promise<OptimizationTask> {
  return json(await fetch(`${apiBase}/resume-polish-tasks`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) }))
}

export async function getOptimizationTask(taskId: string): Promise<OptimizationTask> {
  return json(await fetch(`${apiBase}/optimization-tasks/${encodeURIComponent(taskId)}`))
}

export async function startOptimizationTask(taskId: string): Promise<OptimizationTask> {
  return json(await fetch(`${apiBase}/optimization-tasks/${encodeURIComponent(taskId)}/start`, { method: 'POST' }))
}

export function optimizationEventsUrl(taskId: string): string {
  return `${apiBase}/optimization-tasks/${encodeURIComponent(taskId)}/events`
}

export async function cancelOptimizationTask(taskId: string): Promise<OptimizationTask> {
  return json(await fetch(`${apiBase}/optimization-tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }))
}

export type RetryPreview = {
  task_id: string
  status: string
  retried_from: string
  input_snapshot: Record<string, unknown>
  service: string
  config_revision: number
}

export async function retryOptimizationTask(taskId: string): Promise<RetryPreview> {
  return json(await fetch(`${apiBase}/optimization-tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' }))
}
