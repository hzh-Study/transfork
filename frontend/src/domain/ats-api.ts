/** 工单 11/12：ATS 检测 —— 本地检测（文本 + 版式来源）、检测记录与整改确认。 */

export type AtsDetectableStatus = 'detectable' | 'undetectable'
export type RemediationState = 'pending' | 'accepted' | 'rejected' | 'edited'
/** 版式来源三选一：保留源文件（默认）/ 本次临时文件 / 纯文本 */
export type AtsCheckSource = 'auto' | 'retained' | 'text_only'
/** UI 来源选择：temp 走临时文件上传端点，其余映射为 AtsCheckSource */
export type AtsSourceMode = 'auto' | 'temp' | 'text_only'

export interface AtsItem {
  key: string
  title: string
  status: AtsDetectableStatus
  score: number | null
  evidence: string[]
  guidance: string | null
}

export interface AtsDimension {
  key: string
  title: string
  status: AtsDetectableStatus
  score: number | null
  coverage: { detectable: number; total: number }
  items: AtsItem[]
}

export interface AtsComposite {
  score: number | null
  basis: string
  detectable_dimensions: number
  total_dimensions: number
}

export interface AtsCoverage {
  dimensions_detectable: number
  dimensions_total: number
  items_detectable: number
  items_total: number
}

export interface AtsRemediationTarget {
  section_type: string
  field: 'entry' | 'title'
  entry_index: number | null
}

export interface AtsRemediation {
  id: string
  kinds: string[]
  title: string
  location: string
  target: AtsRemediationTarget
  original_text: string
  proposed_text: string
  state?: RemediationState
  decided_at?: string | null
  conflict?: { blocked: boolean; reason: string | null }
}

export interface AtsSource {
  kind: 'text_only' | 'retained' | 'temp'
  label: string
  /** 版式来源文件名（保留源文件 / 临时文件） */
  name?: string
  /** 临时文件与版本内容可能不一致的非阻断核对提示 */
  mismatch_hint?: string
}

export interface AtsAnalysis {
  source: AtsSource
  dimensions: AtsDimension[]
  composite: AtsComposite
  coverage: AtsCoverage
  remediations: AtsRemediation[]
  unrecognized_offenses: string[]
}

export interface AtsRecord {
  id: string
  type: string
  created_at: string
  resume_id: number
  resume_name: string | null
  raw_revision: number
  structure_revision: number
  source: AtsSource | null
  /** 来源类型与名称（记录列表展示） */
  source_kind: 'text_only' | 'retained' | 'temp'
  source_name: string | null
  analysis: AtsAnalysis
  input_snapshot: { sections: unknown[]; unrecognizedSegments: string[] }
  remediation_states: Record<string, { state: RemediationState; decided_at?: string | null }>
  remediations: AtsRemediation[]
  input_stale: boolean
  /** 所用保留源文件被修改、替换或删除 → 记录基于旧内容 */
  source_stale: boolean
}

export interface AtsApplyAction {
  record_id: string
  suggestion_id: string
  action: 'accept' | 'reject' | 'edit'
  text?: string
}

export interface AtsApplyResult {
  wrote: boolean
  states: Record<string, Record<string, RemediationState>>
  history_added: number
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : 'ATS 检测请求失败。')
  }
  return response.json() as Promise<T>
}

/** 用户主动发起一次本地检测（不调用模型、不外发简历）。source 默认 auto（保留源文件→纯文本回退）。 */
export async function createAtsCheck(source: AtsCheckSource = 'auto'): Promise<AtsRecord> {
  const body = await json<{ record: AtsRecord }>(
    await fetch(`${apiBase}/ats/checks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source }),
    }),
  )
  return body.record
}

/** 为本次检测临时选择 PDF/.docx：仅本次读取、不持久化（工单 12）。 */
export async function createAtsCheckTempFile(file: File): Promise<AtsRecord> {
  const form = new FormData()
  form.append('file', file)
  const body = await json<{ record: AtsRecord }>(
    await fetch(`${apiBase}/ats/checks/temp-file`, { method: 'POST', body: form }),
  )
  return body.record
}

/** 版本保留源文件的元信息（没有保留文件时为 null）。 */
export async function fetchRetainedSourceFile(
  versionId: number,
): Promise<{ filename: string; size: number } | null> {
  const response = await fetch(`${apiBase}/resume-versions/${versionId}/source-file`)
  if (!response.ok) return null
  const body = (await response.json()) as { source_file?: { filename: string; size: number } }
  return body.source_file ?? null
}

/** 当前选中简历版本的检测记录（时间倒序）。 */
export async function listAtsRecords(): Promise<{
  records: AtsRecord[]
  resume_id: number | null
  resume_name: string | null
}> {
  return json(await fetch(`${apiBase}/ats/records`))
}

export async function getAtsRecord(recordId: string): Promise<AtsRecord> {
  const body = await json<{ record: AtsRecord }>(
    await fetch(`${apiBase}/ats/records/${recordId}`),
  )
  return body.record
}

/** 单条记录删除（不可恢复，前端先确认）。 */
export async function deleteAtsRecord(recordId: string): Promise<void> {
  await json(await fetch(`${apiBase}/ats/records/${recordId}`, { method: 'DELETE' }))
}

/** 文本整改逐条接受/拒绝/编辑的统一写入口。 */
export async function applyAtsActions(actions: AtsApplyAction[]): Promise<AtsApplyResult> {
  return json(
    await fetch(`${apiBase}/ats/suggestions/apply`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ actions }),
    }),
  )
}

/** 单条 ATS 检测记录的 PDF 导出。 */
export async function fetchAtsRecordPdf(recordId: string): Promise<Blob> {
  const response = await fetch(`${apiBase}/exports/ats-record`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ record_id: recordId, format: 'pdf' }),
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? 'ATS 记录导出失败。')
  }
  return response.blob()
}
