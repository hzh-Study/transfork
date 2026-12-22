// 身份资料 API（V2 工单 04）：手动 CRUD + 按次放行预览。
// 身份资料只由可信使用者手动维护，接口不提供任何自动提取入口。

export type IdentityField = {
  id: number
  kind: 'name' | 'phone' | 'email' | 'address' | 'other'
  label: string
  value: string
  created_at: string
  updated_at: string
}

export type IdentityPreviewItem = {
  id: number
  kind: IdentityField['kind']
  label: string
  released: boolean
  filtered: boolean
}

export type IdentityPreview = {
  text: string
  released: number[]
  filtered: number[]
  fields: IdentityPreviewItem[]
}

export const IDENTITY_KIND_OPTIONS: { value: IdentityField['kind']; label: string }[] = [
  { value: 'name', label: '姓名' },
  { value: 'phone', label: '电话' },
  { value: 'email', label: '邮箱' },
  { value: 'address', label: '住址' },
  { value: 'other', label: '其他' },
]

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : '身份资料请求失败。')
  }
  return response.json() as Promise<T>
}

export async function listIdentityFields(): Promise<IdentityField[]> {
  const value = await json<{ fields: IdentityField[] }>(await fetch(`${apiBase}/identity-fields`))
  return value.fields
}

export async function createIdentityField(payload: {
  kind: IdentityField['kind']
  value: string
  label?: string
}): Promise<IdentityField> {
  const value = await json<{ field: IdentityField }>(
    await fetch(`${apiBase}/identity-fields`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return value.field
}

export async function updateIdentityField(
  fieldId: number,
  payload: { value?: string; label?: string },
): Promise<IdentityField> {
  const value = await json<{ field: IdentityField }>(
    await fetch(`${apiBase}/identity-fields/${fieldId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return value.field
}

export async function deleteIdentityField(fieldId: number): Promise<void> {
  await json<{ deleted: boolean }>(
    await fetch(`${apiBase}/identity-fields/${fieldId}`, { method: 'DELETE' }),
  )
}

/** 按次放行预览：默认过滤全部字段，allowedIds 为本次明确放行的字段 id。 */
export async function previewIdentityRelease(allowedIds: number[]): Promise<IdentityPreview> {
  return json<IdentityPreview>(
    await fetch(`${apiBase}/identity-fields/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ allowed_ids: allowedIds }),
    }),
  )
}
