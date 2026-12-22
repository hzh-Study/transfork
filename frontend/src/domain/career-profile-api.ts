export type CareerEntryType =
  | 'work_experience'
  | 'project_experience'
  | 'skill'
  | 'certificate'
  | 'award'
  | 'education'

export type CareerEntryStatus = 'draft' | 'pending' | 'verified'

export type CareerEntrySource = {
  id: number
  resume_id: number | null
  source_name: string | null
  note: string | null
  source_status: string
  created_at: string
}

export type CareerEntry = {
  id: number
  entry_type: CareerEntryType
  status: CareerEntryStatus
  selectable: boolean
  revision: number
  title: string | null
  body: string | null
  time_start: string | null
  time_end: string | null
  org: string | null
  tags: string[]
  source_note: string | null
  evidence: string | null
  created_at: string
  updated_at: string
  sources?: CareerEntrySource[]
}

export type CareerEntryHistoryItem = {
  id: number
  summary: string
  created_at: string
}

export type CareerEntryDeleteImpact = {
  entry: CareerEntry
  references: {
    id: number
    ref_kind: string
    ref_id: string
    ref_label: string | null
    ref_status: string
  }[]
  sources: {
    id: number
    resume_id: number | null
    source_name: string | null
    source_status: string
  }[]
  history_count: number
}

export type CareerEntryDuplicateHint = {
  id: number
  title: string | null
  org: string | null
  status: CareerEntryStatus
}

export type CareerEntryFilters = {
  entry_type?: CareerEntryType | ''
  status?: CareerEntryStatus | ''
  tags?: string
  org?: string
  time_from?: string
  time_to?: string
  q?: string
  selectable_only?: boolean
}

export type CareerBatchResult = {
  action: string
  executed: boolean
  items: {
    id: number
    ok: boolean
    error?: string
    before?: unknown
    after?: unknown
    preview?: {
      title: string | null
      status: string
      active_references: number
      history_count: number
      sources_count: number
    }
    marked_references?: number
  }[]
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : '职业档案请求失败。')
  }
  return response.json() as Promise<T>
}

export async function listCareerEntries(filters: CareerEntryFilters = {}): Promise<CareerEntry[]> {
  const params = new URLSearchParams()
  if (filters.entry_type) params.set('entry_type', filters.entry_type)
  if (filters.status) params.set('status', filters.status)
  if (filters.tags) params.set('tags', filters.tags)
  if (filters.org) params.set('org', filters.org)
  if (filters.time_from) params.set('time_from', filters.time_from)
  if (filters.time_to) params.set('time_to', filters.time_to)
  if (filters.q) params.set('q', filters.q)
  if (filters.selectable_only) params.set('selectable_only', 'true')
  const query = params.toString()
  const value = await json<{ entries: CareerEntry[] }>(
    await fetch(`${apiBase}/career-profile/entries${query ? `?${query}` : ''}`),
  )
  return value.entries
}

export async function getCareerEntry(entryId: number): Promise<CareerEntry> {
  const value = await json<{ entry: CareerEntry }>(await fetch(`${apiBase}/career-profile/entries/${entryId}`))
  return value.entry
}

export type CareerEntryPayload = {
  entry_type: CareerEntryType
  title?: string | null
  body?: string | null
  time_start?: string | null
  time_end?: string | null
  org?: string | null
  tags?: string[] | null
  source_note?: string | null
  evidence?: string | null
  expected_revision?: number
}

export async function createCareerEntry(
  payload: CareerEntryPayload,
): Promise<{ entry: CareerEntry; duplicate_hints: CareerEntryDuplicateHint[] }> {
  return json(
    await fetch(`${apiBase}/career-profile/entries`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
}

export async function updateCareerEntry(
  entryId: number,
  payload: CareerEntryPayload,
): Promise<{ entry: CareerEntry; changed: string[]; marked_references: number }> {
  return json(
    await fetch(`${apiBase}/career-profile/entries/${entryId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
}

export async function setCareerEntryStatus(
  entryId: number,
  status: CareerEntryStatus,
): Promise<{ entry: CareerEntry; changed: boolean }> {
  return json(
    await fetch(`${apiBase}/career-profile/entries/${entryId}/status`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }),
    }),
  )
}

export async function listCareerEntryHistory(entryId: number): Promise<CareerEntryHistoryItem[]> {
  const value = await json<{ history: CareerEntryHistoryItem[] }>(
    await fetch(`${apiBase}/career-profile/entries/${entryId}/history`),
  )
  return value.history
}

export async function getCareerEntryHistory(
  entryId: number,
  historyId: number,
): Promise<CareerEntryHistoryItem & { state: Record<string, unknown> }> {
  const value = await json<{ entry: CareerEntryHistoryItem & { state: Record<string, unknown> } }>(
    await fetch(`${apiBase}/career-profile/entries/${entryId}/history/${historyId}`),
  )
  return value.entry
}

export async function restoreCareerEntryHistory(entryId: number, historyId: number): Promise<CareerEntry> {
  const value = await json<{ entry: CareerEntry }>(
    await fetch(`${apiBase}/career-profile/entries/${entryId}/history/${historyId}/restore`, { method: 'POST' }),
  )
  return value.entry
}

export async function addCareerEntrySource(
  entryId: number,
  payload: { resume_id: number; note?: string | null },
): Promise<CareerEntry> {
  const value = await json<{ entry: CareerEntry }>(
    await fetch(`${apiBase}/career-profile/entries/${entryId}/sources`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return value.entry
}

export async function getCareerEntryDeleteImpact(entryId: number): Promise<CareerEntryDeleteImpact> {
  return json(await fetch(`${apiBase}/career-profile/entries/${entryId}/delete-impact`))
}

export async function deleteCareerEntry(entryId: number): Promise<{ deleted: boolean; marked_references: number }> {
  return json(await fetch(`${apiBase}/career-profile/entries/${entryId}`, { method: 'DELETE' }))
}

export async function mergeCareerEntry(
  entryId: number,
  payload: { other_id: number; content?: Record<string, 'target' | 'other'>; sources?: 'target' | 'other' | 'both' },
): Promise<{ entry: CareerEntry; merged_id: number }> {
  return json(
    await fetch(`${apiBase}/career-profile/entries/${entryId}/merge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
}

export async function batchCareerEntries(payload: {
  action: 'status' | 'add_tags' | 'remove_tags' | 'delete'
  ids: number[]
  status?: CareerEntryStatus
  tags?: string[]
  confirm?: boolean
}): Promise<CareerBatchResult> {
  return json(
    await fetch(`${apiBase}/career-profile/entries/batch`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
}

// ---- 简历提取候选（工单 05） ----

export type CareerCandidateOrigin = 'structured' | 'unrecognized'

export type CareerCandidateState = 'active' | 'confirmed' | 'discarded'

export type CareerCandidate = {
  id: number
  resume_id: number
  origin: CareerCandidateOrigin
  entry_type: CareerEntryType | null
  state: CareerCandidateState
  title: string | null
  body: string | null
  time_start: string | null
  time_end: string | null
  org: string | null
  tags: string[]
  source_note: string | null
  source_text: string | null
  created_at: string
  updated_at: string
}

export type CareerExtractResult = {
  resume_id: number
  resume_name: string
  raw_revision: number
  structure_revision: number
  candidates: CareerCandidate[]
}

export type CareerCandidatePatch = {
  entry_type?: CareerEntryType
  title?: string | null
  body?: string | null
  time_start?: string | null
  time_end?: string | null
  org?: string | null
  tags?: string[]
  source_note?: string | null
}

export async function extractCareerCandidates(): Promise<CareerExtractResult> {
  return json(await fetch(`${apiBase}/career-profile/extract`, { method: 'POST' }))
}

export async function listCareerCandidates(): Promise<CareerCandidate[]> {
  const value = await json<{ candidates: CareerCandidate[] }>(await fetch(`${apiBase}/career-profile/candidates`))
  return value.candidates
}

export async function updateCareerCandidate(
  candidateId: number,
  payload: CareerCandidatePatch,
): Promise<CareerCandidate> {
  const value = await json<{ candidate: CareerCandidate }>(
    await fetch(`${apiBase}/career-profile/candidates/${candidateId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return value.candidate
}

export async function confirmCareerCandidate(
  candidateId: number,
): Promise<{ candidate: CareerCandidate; entry: CareerEntry }> {
  return json(
    await fetch(`${apiBase}/career-profile/candidates/${candidateId}/confirm`, {
      method: 'POST',
    }),
  )
}

export async function discardCareerCandidate(candidateId: number): Promise<CareerCandidate> {
  const value = await json<{ candidate: CareerCandidate }>(
    await fetch(`${apiBase}/career-profile/candidates/${candidateId}/discard`, { method: 'POST' }),
  )
  return value.candidate
}

// ---- 从档案生成简历（工单 06，确定性拼装，不调用模型） ----

export type ProfileGenerateManualAddition = {
  module: string | null
  text: string
}

export type ProfileGenerateJobTarget = {
  position_name?: string | null
  jd: string
  company?: string | null
}

export type ProfileGeneratePayload = {
  entry_ids: number[]
  identity_field_ids?: number[]
  module_overrides?: Record<string, string>
  manual_additions?: ProfileGenerateManualAddition[]
  job_target?: ProfileGenerateJobTarget | null
}

export type ProfileGeneratePreview = {
  modules: {
    type: string
    title: string
    entries: { entry_id?: number; text: string; origin: string }[]
  }[]
  mapping: { entry_id: number; entry_type: string; module: string | null; title: string | null }[]
  order: { modules: string[]; entries: Record<string, number[]> }
  identity_fields: { field_id: number; kind: string; label: string; value: string }[]
  unrecognized: string[]
  manual_additions: ProfileGenerateManualAddition[]
  job_target: ProfileGenerateJobTarget | null
}

export type ProfileGenerateResult = {
  version: { id: number; name: string; is_selected: boolean }
  resume: { rawText: string; parseStatus: string }
  job_target: { id: number; resume_id: number; position_name: string } | null
  profile_source: Record<string, unknown> | null
}

export async function previewProfileGenerate(payload: ProfileGeneratePayload): Promise<ProfileGeneratePreview> {
  return json(
    await fetch(`${apiBase}/career-profile/generate/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
}

export async function generateResumeFromProfile(
  payload: ProfileGeneratePayload & { name: string },
): Promise<ProfileGenerateResult> {
  return json(
    await fetch(`${apiBase}/career-profile/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
}
