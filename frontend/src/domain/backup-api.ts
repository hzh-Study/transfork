/** 工单 12：加密全量备份与原子恢复的前端契约。 */

export type ScopeItem = {
  table: string
  category: string
  count: number
}

export type CategoryCount = {
  category: string
  count: number
}

export type BackupInventory = {
  scope: ScopeItem[]
  categories: CategoryCount[]
  total_rows: number
}

export type BackupCreateResult = {
  path: string
  created_at: string
  format_version: number
  total_rows: number
  scope: ScopeItem[]
  categories: CategoryCount[]
}

export type BackupPreview = {
  created_at: string
  format_version: number
  migrated_from: number | null
  backup_scope: ScopeItem[]
  backup_categories: CategoryCount[]
  backup_total_rows: number
  replacement_scope: ScopeItem[]
  replacement_total_rows: number
}

export type RestoreCleanup = {
  status: 'ok' | 'failed'
  location?: string
}

export type BackupRestoreResult = {
  restored: boolean
  sessions_invalidated: boolean
  cleanup: RestoreCleanup
  api_keys_recovered: number
  api_keys_reconfigure_required: number
  pre_replace_backup_path: string | null
  format_version: number
  migrated_from: number | null
}

/** 备份/恢复端点的结构化错误：code 供界面分支，message 直接展示。 */
export class BackupApiError extends Error {
  code: string

  constructor(code: string, message: string) {
    super(message)
    this.name = 'BackupApiError'
    this.code = code
  }
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function backupJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as {
      error?: string
      message?: string
      detail?: string
    }
    throw new BackupApiError(
      body.error ?? 'request_failed',
      body.message ?? (typeof body.detail === 'string' ? body.detail : '备份请求失败。'),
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

export async function getBackupInventory(): Promise<BackupInventory> {
  return backupJson(await fetch(`${apiBase}/backup/inventory`))
}

export async function createBackup(
  path: string,
  passphrase: string,
  confirmation: string,
): Promise<BackupCreateResult> {
  return backupJson(await post('/backup/create', { path, passphrase, confirmation }))
}

export async function previewBackup(path: string, passphrase: string): Promise<BackupPreview> {
  return backupJson(await post('/backup/preview', { path, passphrase }))
}

export type RestoreOptions = {
  sourceInstancePassword?: string | null
  preReplaceBackupPath?: string | null
}

export async function restoreBackup(
  path: string,
  passphrase: string,
  options: RestoreOptions = {},
): Promise<BackupRestoreResult> {
  return backupJson(
    await post('/backup/restore', {
      path,
      passphrase,
      source_instance_password: options.sourceInstancePassword ?? null,
      pre_replace_backup_path: options.preReplaceBackupPath ?? null,
    }),
  )
}
