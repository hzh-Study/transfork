/** 工单 01：实例访问密码与锁定生命周期的前端契约。 */

export type InstanceStatus = {
  initialized: boolean
  locked: boolean
  idle_timeout_minutes: number | null
}

export type InstanceSettings = {
  idle_timeout_minutes: number
}

/** 实例端点的结构化错误：code 供界面分支，message 直接展示。 */
export class InstanceApiError extends Error {
  code: string
  retryAfterSeconds: number | null

  constructor(code: string, message: string, retryAfterSeconds: number | null = null) {
    super(message)
    this.name = 'InstanceApiError'
    this.code = code
    this.retryAfterSeconds = retryAfterSeconds
  }
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function instanceJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as {
      error?: string
      message?: string
      detail?: string
      retry_after_seconds?: number
    }
    throw new InstanceApiError(
      body.error ?? 'request_failed',
      body.message ?? (typeof body.detail === 'string' ? body.detail : '实例请求失败。'),
      typeof body.retry_after_seconds === 'number' ? body.retry_after_seconds : null,
    )
  }
  return response.json() as Promise<T>
}

function post(path: string, payload: unknown): Promise<Response> {
  return fetch(`${apiBase}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function getInstanceStatus(): Promise<InstanceStatus> {
  return instanceJson(await fetch(`${apiBase}/instance/status`))
}

export async function setupInstancePassword(password: string, confirmation: string): Promise<InstanceStatus> {
  return instanceJson(await post('/instance/password', { password, confirmation }))
}

export async function unlockInstance(password: string): Promise<{ locked: boolean }> {
  return instanceJson(await post('/instance/unlock', { password }))
}

export async function lockInstance(): Promise<{ locked: boolean; cancelled_running_tasks: number }> {
  return instanceJson(await post('/instance/lock', {}))
}

export async function changeInstancePassword(
  currentPassword: string,
  newPassword: string,
  confirmation: string,
): Promise<{ changed: boolean }> {
  return instanceJson(
    await fetch(`${apiBase}/instance/password`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword, confirmation }),
    }),
  )
}

export async function getInstanceSettings(): Promise<InstanceSettings> {
  return instanceJson(await fetch(`${apiBase}/instance/settings`))
}

export async function updateInstanceSettings(idleTimeoutMinutes: number): Promise<InstanceSettings> {
  return instanceJson(
    await fetch(`${apiBase}/instance/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ idle_timeout_minutes: idleTimeoutMinutes }),
    }),
  )
}

export async function destroyInstance(confirmation: string): Promise<{ destroyed: boolean }> {
  return instanceJson(await post('/instance/destroy', { confirmation }))
}
