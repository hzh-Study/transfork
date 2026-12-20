export type ResultType = 'entry_optimization' | 'full_resume_polish' | 'resume_diagnosis'

export type OptimizationResult = {
  id: string; task_id: string; type: 'entry_optimization' | 'full_resume_polish'; title: string; created_at: string
  raw_revision: number; structure_revision: number; scope: string; input_snapshot: Record<string, unknown>; output: string; config_revision: number
  resume_id?: number; resume_name?: string
}
export type DiagnosisResult = {
  id: string; task_id: string; type: 'resume_diagnosis'; title: string; created_at: string
  raw_revision: number; structure_revision: number; scope: string; input_snapshot: Record<string, unknown>
  diagnosis: { dimensions: Array<{ key: string; name: string; score: number | null; status?: string; evidence: string[]; basis: string }>; overall_score: number | null; issues: Array<{ priority: 'high' | 'medium' | 'low'; location: string; problem: string; reason: string; suggestion: string }>; disclaimer: string }
  config_revision: number
  resume_id?: number; resume_name?: string
}
export type ResultRecord = OptimizationResult | DiagnosisResult
export type CurrentResumeSource = { rawText: string; sections: Array<{ type: string; title: string; order: number; entries: string[] }>; unrecognizedSegments: string[]; isStale?: boolean; parseStatus?: string; rawRevision?: number; structureRevision?: number }

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'
async function read<T>(response: Response): Promise<T> {
  if (!response.ok) { const body = await response.json().catch(() => ({})) as { detail?: string }; throw new Error(body.detail ?? '读取结果失败。') }
  return response.json() as Promise<T>
}
export async function listResults(): Promise<ResultRecord[]> { return (await read<{records: ResultRecord[]}>(await fetch(`${apiBase}/results`))).records }
export async function getOptimizationRecord(id: string): Promise<OptimizationResult> { return (await read<{record: OptimizationResult}>(await fetch(`${apiBase}/optimization-records/${encodeURIComponent(id)}`))).record }
export async function getDiagnosisRecord(id: string): Promise<DiagnosisResult> { return (await read<{record: DiagnosisResult}>(await fetch(`${apiBase}/diagnosis-records/${encodeURIComponent(id)}`))).record }
export async function getCurrentResumeForExport(): Promise<CurrentResumeSource | null> { return (await read<{resume: CurrentResumeSource | null}>(await fetch(`${apiBase}/resume/current`))).resume }
export async function deleteOptimizationRecord(id: string): Promise<void> { await read<{deleted: boolean}>(await fetch(`${apiBase}/optimization-records/${encodeURIComponent(id)}`, { method: 'DELETE' })) }
export async function deleteDiagnosisRecord(id: string): Promise<void> { await read<{deleted: boolean}>(await fetch(`${apiBase}/diagnosis-records/${encodeURIComponent(id)}`, { method: 'DELETE' })) }
export async function deleteCurrentResume(): Promise<void> {
  const { withStallRetry } = await import('./stall-retry')
  await withStallRetry(async () => read<{ deleted: boolean }>(await fetch(`${apiBase}/resume/current`, { method: 'DELETE' })))
}
export async function clearAllLocalData(): Promise<void> {
  const { withStallRetry } = await import('./stall-retry')
  await withStallRetry(async () => read<{ deleted: boolean }>(await fetch(`${apiBase}/clear-all`, { method: 'DELETE' })))
}
