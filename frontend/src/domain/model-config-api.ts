export type ModelConfig = {
  id: number
  name: string
  base_url: string
  model_name: string
  api_key_masked: string
  has_api_key: boolean
  is_selected: boolean
  config_revision: number
}

export type ModelConfigInput = {
  name: string
  base_url: string
  model_name: string
  api_key?: string
}

const apiBase = import.meta.env.VITE_API_BASE_URL ?? '/api'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? '模型配置请求失败。')
  }
  return response.json() as Promise<T>
}

export async function listModelConfigs(): Promise<ModelConfig[]> {
  const result = await json<{ configs: ModelConfig[] }>(await fetch(`${apiBase}/model-configs`))
  return result.configs
}

export async function createModelConfig(config: ModelConfigInput): Promise<ModelConfig> {
  const result = await json<{ config: ModelConfig }>(await fetch(`${apiBase}/model-configs`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(config),
  }))
  return result.config
}

export async function updateModelConfig(id: number, config: ModelConfigInput): Promise<ModelConfig> {
  const result = await json<{ config: ModelConfig }>(await fetch(`${apiBase}/model-configs/${id}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(config),
  }))
  return result.config
}

export async function selectModelConfig(id: number): Promise<ModelConfig> {
  const result = await json<{ config: ModelConfig }>(await fetch(`${apiBase}/model-configs/${id}/select`, { method: 'POST' }))
  return result.config
}

export async function deleteModelConfig(id: number): Promise<void> {
  await json<{ deleted: boolean }>(await fetch(`${apiBase}/model-configs/${id}`, { method: 'DELETE' }))
}

export async function clearModelConfigApiKey(id: number): Promise<ModelConfig> {
  const result = await json<{ config: ModelConfig }>(await fetch(`${apiBase}/model-configs/${id}/api-key`, { method: 'DELETE' }))
  return result.config
}

export async function testModelConfig(id: number): Promise<{ success: boolean; category: string; technical_detail?: string | null }> {
  return json(await fetch(`${apiBase}/model-configs/${id}/test-connection`, { method: 'POST' }))
}

export async function confirmResumeOutbound(id: number): Promise<ModelConfig> {
  const result = await json<{ config: ModelConfig }>(await fetch(`${apiBase}/model-configs/${id}/confirm-resume-outbound`, { method: 'POST' }))
  return result.config
}
