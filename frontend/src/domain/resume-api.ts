import type { StructuredResume } from './resume'

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

export async function getCurrentResume(): Promise<StructuredResume | null> {
  const response = await fetch(`${apiBase}/resume/current`)
  if (!response.ok) throw new Error('读取简历失败，请稍后重试。')
  const value = (await response.json()) as { resume: StructuredResume | null }
  return value.resume
}

export async function saveResume(rawText: string): Promise<StructuredResume> {
  const response = await fetch(`${apiBase}/resume/current`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ raw_text: rawText }),
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '保存解析失败，原始简历文本已保留。')
  }
  const value = (await response.json()) as { resume: StructuredResume }
  return value.resume
}

export async function retryParseResume(): Promise<StructuredResume> {
  const response = await fetch(`${apiBase}/resume/current/parse`, { method: 'POST' })
  if (!response.ok) throw new Error('重新解析失败，原始简历文本仍已保存。')
  const value = (await response.json()) as { resume: StructuredResume }
  return value.resume
}
