/** 面试准备（工单 08）：预览、任务生命周期、记录/题目版本、历史与导出。 */

import type { CareerEntry } from './career-profile-api'
import type {
  ModelServiceView,
  TaskGenerationParams,
  TaskPreviewView,
  TemplateSnapshot,
} from './generation-task-types'
import type { IdentityField } from './identity-api'

export type InterviewInput = {
  resume_id?: number
  raw_revision: number
  structure_revision: number
  config_id: number
  job_target_id?: number | null
  /** 显式选择的已核实档案条目；未核实条目后端 422 拒绝 */
  career_entry_ids: number[]
  /** 未识别内容默认不发送，主动勾选才进入最终输入 */
  include_unrecognized: boolean
  /** 按次逐字段放行的直接身份信息 */
  allowed_identity_ids: number[]
  categories: string[]
  question_count: number
  supplementary_context: string
  /** 一次任务最多一个模板（工单 11 AC2）；创建时钉入内容快照 */
  template_id?: number | null
}

export type InterviewService = {
  config_id: number
  name: string
  base_url: string
  model_name: string
  config_revision: number
}

export type InterviewIdentityFieldState = {
  id: number
  kind: string
  label: string
  released: boolean
  filtered: boolean
}

export type InterviewIdentityReport = {
  released: number[]
  filtered: number[]
  fields: InterviewIdentityFieldState[]
}

export type InterviewSnapshotSection = {
  type: string | null
  title: string | null
  order: number | null
  entries: string[]
}

export type InterviewSnapshotCareerEntry = {
  id: number
  entry_type: string
  title: string | null
  body: string | null
  time_start: string | null
  time_end: string | null
  org: string | null
  tags: string[]
  evidence: string | null
}

export type InterviewTargetSnapshot = {
  id: number
  position_name: string
  jd: string
  company: string | null
}

export type InterviewSnapshot = {
  scope: string
  sections: InterviewSnapshotSection[]
  career_entries: InterviewSnapshotCareerEntry[]
  job_target: InterviewTargetSnapshot | null
  unrecognized_segments: string[]
  supplementary_context: string
  categories: string[]
  question_count: number
  include_unrecognized: boolean
  identity: { released: number[]; filtered: number[]; selected: unknown[] }
  final_text: string
}

export type InterviewPreview = {
  input_snapshot: InterviewSnapshot
  final_text: string
  identity: InterviewIdentityReport
  service: InterviewService
  /** 工单 11 AC3：生成参数、模板快照与事实约束摘要随预览一并展示 */
  params: TaskGenerationParams
  template: TemplateSnapshot | null
  fact_constraints: string[]
  raw_revision: number
  structure_revision: number
}

export type InterviewTaskRecordRef = {
  id: string
  type: string
  raw_revision: number
  structure_revision: number
  question_count?: number
  record_id?: string
  question_id?: number
  version_id?: number
}

export type InterviewTask = {
  task_id: string
  status: string
  record: InterviewTaskRecordRef | null
  error_category?: string | null
  input_snapshot?: InterviewSnapshot | null
  service?: ModelServiceView | null
  params?: TaskGenerationParams | null
  config_revision: number
  final_text?: string | null
  identity?: InterviewIdentityReport | null
  question_id?: number
}

export type InterviewQuestionContent = {
  question: string
  star_points: string[]
  reference_answer: string
  needs_more_info: boolean
}

export type InterviewQuestionVersion = {
  id: number
  seq: number
  source: 'model' | 'user_edit'
  content: InterviewQuestionContent
  is_current: boolean
  created_at: string
}

export type InterviewQuestion = {
  id: number
  category: string
  category_label: string
  order_index: number
  deleted: boolean
  current_version: InterviewQuestionVersion | null
  versions: InterviewQuestionVersion[]
}

export type InterviewRecord = {
  id: string
  task_id: string
  type: 'interview_preparation'
  created_at: string
  resume_id: number | null
  resume_name: string | null
  raw_revision: number
  structure_revision: number
  config_revision: number
  status: 'generating' | 'organizing' | 'ready'
  status_label: string
  input_snapshot: InterviewSnapshot
  target_snapshot: InterviewTargetSnapshot | null
  generation_params: {
    mode?: string
    categories?: string[]
    question_count?: number
    supplementary_context?: string
    include_unrecognized?: boolean
    allowed_identity_ids?: number[]
    career_entry_ids?: number[]
    job_target_id?: number | null
    structure_revision?: number
    template_snapshot?: unknown
  }
  advice_original: string | null
  advice_current: string | null
  input_stale: boolean
  target_stale: boolean
  questions?: InterviewQuestion[]
}

export type InterviewHistoryEntry = {
  id: number
  question_id: number | null
  action: string
  summary: string
  created_at: string
}

export const INTERVIEW_CATEGORIES: { value: string; label: string }[] = [
  { value: 'resume_followup', label: '简历经历追问' },
  { value: 'behavioral', label: '行为面试' },
  { value: 'professional', label: '岗位专业问题' },
  { value: 'general', label: '通用问题' },
]

export const INTERVIEW_STATUS_OPTIONS: { value: InterviewRecord['status']; label: string }[] = [
  { value: 'generating', label: '生成中' },
  { value: 'organizing', label: '待整理' },
  { value: 'ready', label: '已准备' },
]

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response, fallback: string): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : fallback)
  }
  return response.json() as Promise<T>
}

export async function previewInterview(input: InterviewInput): Promise<InterviewPreview> {
  return json(
    await fetch(`${apiBase}/interview-preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }),
    '面试准备预览失败。',
  )
}

export async function createInterviewTask(input: InterviewInput): Promise<InterviewTask> {
  return json(
    await fetch(`${apiBase}/interview-tasks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
    }),
    '无法创建面试准备任务。',
  )
}

export async function startInterviewTask(taskId: string): Promise<{ task_id: string; status: string }> {
  return json(
    await fetch(`${apiBase}/interview-tasks/${encodeURIComponent(taskId)}/start`, { method: 'POST' }),
    '无法启动面试准备任务。',
  )
}

export async function getInterviewTask(taskId: string): Promise<InterviewTask> {
  return json(await fetch(`${apiBase}/interview-tasks/${encodeURIComponent(taskId)}`), '任务不存在。')
}

export function interviewEventsUrl(taskId: string): string {
  return `${apiBase}/interview-tasks/${encodeURIComponent(taskId)}/events`
}

export async function cancelInterviewTask(taskId: string): Promise<{ task_id: string; status: string }> {
  return json(
    await fetch(`${apiBase}/interview-tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }),
    '取消任务失败。',
  )
}

export async function retryInterviewTask(
  taskId: string,
): Promise<InterviewTask & { retried_from?: string; preview?: TaskPreviewView }> {
  return json(
    await fetch(`${apiBase}/interview-tasks/${encodeURIComponent(taskId)}/retry`, { method: 'POST' }),
    '重试面试准备任务失败。',
  )
}

export async function listInterviewRecords(): Promise<InterviewRecord[]> {
  const value = await json<{ records: InterviewRecord[] }>(await fetch(`${apiBase}/interview-records`), '读取面试记录失败。')
  return value.records
}

export async function getInterviewRecord(recordId: string): Promise<InterviewRecord> {
  const value = await json<{ record: InterviewRecord }>(
    await fetch(`${apiBase}/interview-records/${encodeURIComponent(recordId)}`),
    '面试记录不存在。',
  )
  return value.record
}

export async function updateInterviewRecordStatus(
  recordId: string,
  status: InterviewRecord['status'],
): Promise<InterviewRecord> {
  const value = await json<{ record: InterviewRecord }>(
    await fetch(`${apiBase}/interview-records/${encodeURIComponent(recordId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }),
    }),
    '更新面试记录状态失败。',
  )
  return value.record
}

export async function deleteInterviewRecord(recordId: string): Promise<void> {
  await json<{ deleted: boolean }>(
    await fetch(`${apiBase}/interview-records/${encodeURIComponent(recordId)}`, { method: 'DELETE' }),
    '删除面试记录失败。',
  )
}

export async function regenerateInterviewQuestion(
  recordId: string,
  questionId: number,
): Promise<InterviewTask> {
  return json(
    await fetch(
      `${apiBase}/interview-records/${encodeURIComponent(recordId)}/questions/${questionId}/regenerate`,
      { method: 'POST' },
    ),
    '单题重生成失败。',
  )
}

export async function editInterviewQuestion(
  recordId: string,
  questionId: number,
  payload: { question?: string; star_points?: string[]; reference_answer?: string },
): Promise<{ question: InterviewQuestion }> {
  return json(
    await fetch(`${apiBase}/interview-records/${encodeURIComponent(recordId)}/questions/${questionId}/edit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
    '编辑题目失败。',
  )
}

export async function deleteInterviewQuestion(recordId: string, questionId: number): Promise<{ question: InterviewQuestion }> {
  return json(
    await fetch(`${apiBase}/interview-records/${encodeURIComponent(recordId)}/questions/${questionId}/delete`, {
      method: 'POST',
    }),
    '删除题目失败。',
  )
}

export async function selectInterviewQuestionVersion(
  recordId: string,
  questionId: number,
  versionId: number,
): Promise<{ question: InterviewQuestion }> {
  return json(
    await fetch(
      `${apiBase}/interview-records/${encodeURIComponent(recordId)}/questions/${questionId}/versions/${versionId}/select`,
      { method: 'POST' },
    ),
    '选择题目版本失败。',
  )
}

export async function listInterviewRecordHistory(recordId: string): Promise<InterviewHistoryEntry[]> {
  const value = await json<{ history: InterviewHistoryEntry[] }>(
    await fetch(`${apiBase}/interview-records/${encodeURIComponent(recordId)}/history`),
    '读取编辑历史失败。',
  )
  return value.history
}

export async function restoreInterviewRecordHistory(recordId: string, historyId: number): Promise<void> {
  await json<{ restored: boolean }>(
    await fetch(`${apiBase}/interview-records/${encodeURIComponent(recordId)}/history/${historyId}/restore`, {
      method: 'POST',
    }),
    '恢复历史失败。',
  )
}

export async function editInterviewAdvice(recordId: string, advice: string): Promise<{ advice_current: string }> {
  return json(
    await fetch(`${apiBase}/interview-records/${encodeURIComponent(recordId)}/advice`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ advice }),
    }),
    '编辑准备建议失败。',
  )
}

export async function fetchInterviewHandbookExport(payload: {
  record_id: string
  format: 'txt' | 'md' | 'pdf' | 'docx'
  question_ids?: number[]
  include_source_meta?: boolean
}): Promise<Blob> {
  const response = await fetch(`${apiBase}/exports/interview-handbook`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : '导出失败。')
  }
  return response.blob()
}

export type { CareerEntry, IdentityField }
