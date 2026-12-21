const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

export type ServerExportFormat = 'pdf' | 'docx'
export type ExportSource = 'current_resume' | 'full_optimization'

/** 请求后端生成 PDF/DOCX 导出文件；失败时抛出后端 detail 文案。 */
export async function fetchResumeDocument(payload: {
  format: ServerExportFormat
  source: ExportSource
  record_id?: string
}): Promise<Blob> {
  const response = await fetch(`${apiBase}/exports/resume-document`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(body.detail ?? '导出失败。')
  }
  return response.blob()
}

/** 请求后端生成完整优化报告 PDF（工单 13）：绑定一条全文优化记录，诊断可选。 */
export async function fetchOptimizationReport(payload: {
  record_id: string
  diagnosis_record_id?: string
}): Promise<Blob> {
  const response = await fetch(`${apiBase}/exports/optimization-report`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...payload, format: 'pdf' }),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(body.detail ?? '导出失败。')
  }
  return response.blob()
}
