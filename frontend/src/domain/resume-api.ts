import type { StructuredResume } from './resume'

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

export async function getCurrentResume(): Promise<StructuredResume | null> {
  const response = await fetch(`${apiBase}/resume/current`)
  if (!response.ok) throw new Error('读取简历失败，请稍后重试。')
  const value = (await response.json()) as { resume: StructuredResume | null }
  return value.resume
}

export async function saveResume(rawText: string, versionName?: string): Promise<StructuredResume> {
  const response = await fetch(`${apiBase}/resume/current`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(versionName ? { raw_text: rawText, version_name: versionName } : { raw_text: rawText }),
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

export async function saveStructuredResume(resume: StructuredResume): Promise<StructuredResume> {
  const response = await fetch(`${apiBase}/resume/current/structured`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      sections: resume.sections,
      raw_revision: resume.rawRevision ?? 1,
      structure_revision: resume.structureRevision ?? 0,
    }),
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '结构化简历保存失败。')
  }
  const value = (await response.json()) as { resume: StructuredResume }
  return value.resume
}

export async function saveRawResumeText(rawText: string): Promise<StructuredResume> {
  const response = await fetch(`${apiBase}/resume/current/source`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ raw_text: rawText }),
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '原始简历文本保存失败。')
  }
  const value = (await response.json()) as { resume: StructuredResume }
  return value.resume
}

export async function previewResumeParse(rawText: string, rawRevision: number, structureRevision: number): Promise<StructuredResume> {
  const response = await fetch(`${apiBase}/resume/current/parse-preview`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ raw_text: rawText, raw_revision: rawRevision, structure_revision: structureRevision, staged_import: rawRevision === 0 }),
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '重新解析失败，当前简历未更改。')
  }
  const value = (await response.json()) as { resume: StructuredResume }
  return value.resume
}

export async function replaceResume(rawText: string, rawRevision: number, structureRevision: number, versionName?: string): Promise<StructuredResume> {
  const response = await fetch(`${apiBase}/resume/current/replace`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(
      versionName
        ? { raw_text: rawText, raw_revision: rawRevision, structure_revision: structureRevision, version_name: versionName }
        : { raw_text: rawText, raw_revision: rawRevision, structure_revision: structureRevision },
    ),
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '简历替换失败，当前简历未更改。')
  }
  const value = (await response.json()) as { resume: StructuredResume }
  return value.resume
}
