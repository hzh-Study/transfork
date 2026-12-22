/** 工单 11：V2 生成任务统一预览/服务/模板类型（08/09 共用）。 */

export type ModelServiceView = {
  config_id: number
  name: string
  base_url: string
  model_name: string
  config_revision: number
}

export type TemplateSnapshot = {
  template_id: number
  template_name: string
  format_version: string
  optimization_rules: string[]
  keyword_preferences: string[]
  expression_style: string
  snapshot_at: string
}

export type TaskGenerationParams = Record<string, unknown> & {
  template_snapshot?: TemplateSnapshot | null
}

export type TaskPreviewView = {
  final_text: string
  service: ModelServiceView
  identity: {
    released: number[]
    filtered: number[]
    fields: Array<{ id: number; kind: string; label: string; released: boolean; filtered: boolean }>
  }
  params: TaskGenerationParams
  template: TemplateSnapshot | null
  fact_constraints: string[]
}
