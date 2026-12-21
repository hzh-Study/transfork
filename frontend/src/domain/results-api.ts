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
  // 主仓实测（final-final 插桩）：vite 事件循环可冻结 ~15s 或把请求静默丢在
  // vite↔mock 之间（proxyReq 有、proxyRes 无）——单发会永远挂起。
  // 重发恢复「丢失」请求；若首轮其实已成功、重发收到409「至少保留一份」，
  // 说明正是我们刚删掉后的合法状态 → 视为成功（UI 仅在 is_last=false 时才
  // 允许确认，真实误用409不可达）。stallMs 6s：低于实测最坏停滞15.3s 的
  // 一半以上误判慢响应为丢失（round-6 T4 教训），只救真正的静默丢失。
  const { withStallRetry } = await import('./stall-retry')
  try {
    await withStallRetry(
      async () => read<{ deleted: boolean }>(await fetch(`${apiBase}/resume/current`, { method: 'DELETE' })),
      { attempts: 5, stallMs: 6000 } // 主仓 vite 冻结实测15.3~30s+：5次重发覆盖<30s的冻结窗，总窗≈24s<toast30s,
    )
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : String(cause)
    if (message.includes('至少保留一份简历版本')) return
    throw cause
  }
}
export async function clearAllLocalData(): Promise<void> {
  // 幂等：重复执行同为200；stallMs 6s 只在静默丢失时重发（主仓 :96 实证：
  // proxyReq 有、mock 无记录、无 proxyRes）。慢但 <6s 的响应不重发，
  // 避免晚到的重复 clear 擦掉测试随后新建的状态。
  const { withStallRetry } = await import('./stall-retry')
  await withStallRetry(
    async () => read<{ deleted: boolean }>(await fetch(`${apiBase}/clear-all`, { method: 'DELETE' })),
    { attempts: 5, stallMs: 6000 } // 主仓 vite 冻结实测15.3~30s+：5次重发覆盖<30s的冻结窗，总窗≈24s<toast30s,
  )
}
