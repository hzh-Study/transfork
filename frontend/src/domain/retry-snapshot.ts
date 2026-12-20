/** 重试预览输入快照渲染：诊断与优化/全文润色共用（原分别内联于两个 View）。 */
export function retrySnapshotText(snapshot: unknown): string {
  if (!snapshot || typeof snapshot !== 'object') return '（原任务未保留输入快照）'
  const data = snapshot as Record<string, unknown>
  if (typeof data.entry_text === 'string') {
    const lines = [data.entry_text]
    if (typeof data.additional_request === 'string' && data.additional_request.trim()) {
      lines.push(`补充要求：${data.additional_request}`)
    }
    return lines.join('\n\n')
  }
  const sections = Array.isArray(data.sections) ? (data.sections as Array<Record<string, unknown>>) : []
  const rendered: string[] = []
  for (const section of sections) {
    const entries = Array.isArray(section.entries) ? (section.entries as string[]) : []
    rendered.push(`## ${String(section.title || section.type || '')}`)
    rendered.push(...entries)
    rendered.push('')
  }
  const segments = Array.isArray(data.unrecognized_segments) ? (data.unrecognized_segments as string[]) : []
  if (segments.length) {
    rendered.push('## 未识别内容')
    rendered.push(...segments)
  }
  // 匹配任务快照携带所选岗位目标（工单 08）
  const target = data.job_target as { position_name?: string; jd?: string; company?: string | null } | undefined
  if (target && typeof target.jd === 'string') {
    rendered.push('')
    rendered.push(`## 岗位目标${target.position_name ? `：${target.position_name}` : ''}`)
    rendered.push(target.jd)
    if (target.company) rendered.push(target.company)
  }
  return rendered.join('\n').trim() || JSON.stringify(data, null, 2)
}
