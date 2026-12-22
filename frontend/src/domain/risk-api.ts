/** 工单 07：本地风险与合规检测 —— 六类规则、检测记录与用户处理状态。 */

export type RiskCategory =
  | '时间断层'
  | '经历矛盾'
  | '疑似夸大'
  | '敏感信息'
  | '歧视性信息'
  | '缺乏佐证'

export type RiskLevel = '高' | '中' | '低' | '无法判断'
export type RiskFindingState = '已核实' | '计划修改' | '忽略'

export const RISK_FINDING_STATES: RiskFindingState[] = ['已核实', '计划修改', '忽略']

export interface RiskFindingLocation {
  section_type?: string | null
  section_title?: string | null
  entry_index?: number | null
  segment_index?: number | null
}

export interface RiskFinding {
  id: string
  category: RiskCategory
  rule_version: string
  rule_id: string
  level: RiskLevel
  evidence: string
  location: RiskFindingLocation
  reason: string
  limits: string
  suggestion: string
  undecidable_reason: string | null
  state?: RiskFindingState | null
  note?: string
  decided_at?: string | null
}

export interface RiskResults {
  rule_version: string
  findings: RiskFinding[]
  level_totals: { 高: number; 中: number; 低: number }
  undecidable_count: number
}

export interface RiskRecord {
  id: string
  type: string
  created_at: string
  resume_id: number
  resume_name: string | null
  raw_revision: number
  structure_revision: number
  rule_version: string
  results: RiskResults
  input_snapshot: { sections: unknown[]; unrecognizedSegments: string[] }
  finding_states: Record<
    string,
    { state: RiskFindingState; note?: string; decided_at?: string | null }
  >
  input_stale: boolean
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : '风险检测请求失败。')
  }
  return response.json() as Promise<T>
}

/** 用户主动发起一次本地风险检测（不调用模型、不外发简历、不建任务）。 */
export async function createRiskCheck(): Promise<RiskRecord> {
  const body = await json<{ record: RiskRecord }>(
    await fetch(`${apiBase}/risk/checks`, { method: 'POST' }),
  )
  return body.record
}

/** 当前选中简历版本的风险检测记录（时间倒序）。 */
export async function listRiskRecords(): Promise<{
  records: RiskRecord[]
  resume_id: number | null
  resume_name: string | null
}> {
  return json(await fetch(`${apiBase}/risk/records`))
}

export async function getRiskRecord(recordId: string): Promise<RiskRecord> {
  const body = await json<{ record: RiskRecord }>(
    await fetch(`${apiBase}/risk/records/${recordId}`),
  )
  return body.record
}

/** 逐条设置处理状态与备注；state 为 null 表示清除（状态是用户决定，不是系统确认）。 */
export async function updateRiskFindingState(
  recordId: string,
  findingId: string,
  payload: { state: RiskFindingState | null; note?: string | null },
): Promise<RiskRecord> {
  const body = await json<{ record: RiskRecord }>(
    await fetch(`${apiBase}/risk/records/${recordId}/findings/${findingId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return body.record
}

/** 单条记录删除（连同输入快照，不可恢复；前端先确认）。 */
export async function deleteRiskRecord(recordId: string): Promise<void> {
  await json(await fetch(`${apiBase}/risk/records/${recordId}`, { method: 'DELETE' }))
}
