/** 岗位类别与优化强度（GLOSSARY「岗位类别」「优化强度」；工单 09）。

 * 与后端 main.py 的 JOB_CATEGORIES / OPTIMIZATION_STRENGTHS 保持一致：
 * 七类岗位 + 通用的内置只读集合，不支持自定义或组合；强度三档默认中度。
 */
export const JOB_CATEGORIES = ['通用', '前端开发', '后端开发', '产品经理', '运营', '设计', '市场', '人事行政'] as const

export const OPTIMIZATION_STRENGTHS = ['轻度', '中度', '深度'] as const

export const DEFAULT_OPTIMIZATION_STRENGTH = '中度'

/** 各强度的结构自由度说明（展示用；事实边界三档一致，由后端提示固定约束）。 */
export const STRENGTH_DESCRIPTIONS: Record<string, string> = {
  轻度: '润色措辞，保持段落与要点顺序',
  中度: '可调整句式与要点顺序',
  深度: '可重组段落并改写表达',
}

/** 岗位规则作用范围提示（展示用）：只调整关注重点、词汇与表达，不新增事实。 */
export const ROLE_RULE_SCOPE_NOTE =
  '岗位规则只调整关注重点、专业词汇和表达逻辑，不添加无依据的事实；不用于诊断、匹配或 ATS。'
