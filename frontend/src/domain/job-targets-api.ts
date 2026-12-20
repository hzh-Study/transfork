export type JobTarget = {
  id: number
  resume_id: number
  position_name: string
  jd: string
  company: string | null
  created_at: string
  updated_at: string
}

export type JobTargetImpact = {
  target: JobTarget
  tasks: number
  running_tasks: number
  /** 08/10 绑定列到位后自动出现的关联记录计数（如 matching_records） */
  bound_records: Record<string, number>
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(typeof body.detail === 'string' ? body.detail : '岗位目标请求失败。')
  }
  return response.json() as Promise<T>
}

export async function listJobTargets(versionId: number): Promise<JobTarget[]> {
  const value = await json<{ targets: JobTarget[] }>(await fetch(`${apiBase}/resume-versions/${versionId}/job-targets`))
  return value.targets
}

export async function createJobTarget(
  versionId: number,
  payload: { jd: string; position_name?: string; company?: string | null },
): Promise<JobTarget> {
  const value = await json<{ target: JobTarget }>(
    await fetch(`${apiBase}/resume-versions/${versionId}/job-targets`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return value.target
}

export async function updateJobTarget(
  targetId: number,
  payload: { position_name?: string | null; jd?: string; company?: string | null },
): Promise<JobTarget> {
  const value = await json<{ target: JobTarget }>(
    await fetch(`${apiBase}/job-targets/${targetId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  )
  return value.target
}

export async function getJobTargetDeletionImpact(targetId: number): Promise<JobTargetImpact> {
  return json(await fetch(`${apiBase}/job-targets/${targetId}/deletion-impact`))
}

export async function deleteJobTarget(targetId: number): Promise<{ deleted: boolean; cancelled_running_tasks: number }> {
  return json(await fetch(`${apiBase}/job-targets/${targetId}`, { method: 'DELETE' }))
}
