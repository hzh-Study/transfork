export type Template = {
  id: number
  name: string
  optimization_rules: string[]
  keyword_preferences: string[]
  expression_style: string
  format_version: string
  enabled: boolean
  created_at: string
  updated_at: string
}

export type TemplateInput = {
  name: string
  optimization_rules: string[]
  keyword_preferences: string[]
  expression_style: string
  confirm_sensitive?: boolean
}

export type TemplateWarning = { code: string; message: string }

export type TemplateDiff = Record<string, { old: unknown; new: unknown }>

/** 后端 4xx 的结构化错误：稳定错误码 + 可选警告/差异（工单 10 契约）。 */
export class TemplateApiError extends Error {
  readonly status: number
  readonly code: string
  readonly warnings: TemplateWarning[]
  readonly diff: TemplateDiff | null
  readonly existingId: number | null

  constructor(
    status: number,
    code: string,
    message: string,
    warnings: TemplateWarning[] = [],
    diff: TemplateDiff | null = null,
    existingId: number | null = null,
  ) {
    super(message)
    this.name = 'TemplateApiError'
    this.status = status
    this.code = code
    this.warnings = warnings
    this.diff = diff
    this.existingId = existingId
  }
}

export type ImportOptions = {
  mode?: '' | 'save_as' | 'replace'
  newName?: string
  confirmSensitive?: boolean
  confirmReplace?: boolean
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${apiBase}${path}`, init)
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as {
      error?: string
      message?: string
      detail?: string
      warnings?: TemplateWarning[]
      diff?: TemplateDiff
      existing_id?: number
    }
    throw new TemplateApiError(
      response.status,
      body.error ?? 'request_failed',
      body.message ?? body.detail ?? '模板请求失败。',
      body.warnings ?? [],
      body.diff ?? null,
      body.existing_id ?? null,
    )
  }
  return response.json() as Promise<T>
}

function jsonInit(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

export async function listTemplates(): Promise<Template[]> {
  const result = await request<{ templates: Template[] }>('/templates')
  return result.templates
}

export async function getTemplate(id: number): Promise<Template> {
  const result = await request<{ template: Template }>(`/templates/${id}`)
  return result.template
}

export async function createTemplate(input: TemplateInput): Promise<Template> {
  const result = await request<{ template: Template }>('/templates', jsonInit('POST', input))
  return result.template
}

export async function updateTemplate(id: number, input: Partial<TemplateInput>): Promise<Template> {
  const result = await request<{ template: Template }>(`/templates/${id}`, jsonInit('PUT', input))
  return result.template
}

export async function setTemplateEnabled(id: number, enabled: boolean): Promise<Template> {
  const result = await request<{ template: Template }>(`/templates/${id}/${enabled ? 'enable' : 'disable'}`, {
    method: 'POST',
  })
  return result.template
}

export async function deleteTemplate(id: number): Promise<void> {
  await request<{ deleted: boolean }>(`/templates/${id}`, { method: 'DELETE' })
}

export async function importTemplate(file: File, options: ImportOptions = {}): Promise<Template> {
  const form = new FormData()
  form.append('file', file)
  if (options.mode) form.append('mode', options.mode)
  if (options.newName) form.append('new_name', options.newName)
  if (options.confirmSensitive) form.append('confirm_sensitive', 'true')
  if (options.confirmReplace) form.append('confirm_replace', 'true')
  const result = await request<{ template: Template }>('/templates/import', { method: 'POST', body: form })
  return result.template
}

/** 导出为 JSON 文件 blob（预览确认后才调用；响应只有模板定义）。 */
export async function exportTemplateFile(id: number): Promise<{ blob: Blob; filename: string }> {
  const response = await fetch(`${apiBase}/templates/${id}/export`)
  if (!response.ok) {
    throw new TemplateApiError(response.status, 'export_failed', '模板导出失败。')
  }
  const disposition = response.headers.get('content-disposition') ?? ''
  const match = /filename="([^"]+)"/.exec(disposition)
  return { blob: await response.blob(), filename: match?.[1] ?? `offresume-template-${id}.json` }
}
