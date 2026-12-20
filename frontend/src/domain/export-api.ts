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
