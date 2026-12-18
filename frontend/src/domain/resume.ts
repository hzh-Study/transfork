export const sectionLabels = {
  personal_info: '个人基础信息',
  education: '教育经历',
  work_experience: '工作经历',
  project_experience: '项目经历',
  skills: '技能清单',
  self_evaluation: '自我评价',
} as const

export type SectionType = keyof typeof sectionLabels

export interface ResumeSection {
  type: SectionType
  title: string
  order: number
  entries: string[]
}

export interface StructuredResume {
  rawText: string
  sections: ResumeSection[]
  unrecognizedSegments: string[]
  parseStatus?: 'parsed' | 'parse_failed' | 'not_parsed'
  parseError?: string | null
  rawRevision?: number
  structureRevision?: number
  parsedFromRawRevision?: number
  isStale?: boolean
}

const headingAliases: Array<{ type: SectionType; aliases: string[] }> = [
  { type: 'personal_info', aliases: ['个人基础信息', '个人信息', '个人基本信息', '基本信息', '个人资料', '个人简历'] },
  { type: 'education', aliases: ['教育经历', '教育背景', '教育'] },
  { type: 'work_experience', aliases: ['工作经历', '工作经验', '职业经历', '工作经验及职责'] },
  { type: 'project_experience', aliases: ['项目经历', '项目经验', '项目'] },
  { type: 'skills', aliases: ['技能清单', '专业技能', '技能', '核心技能'] },
  { type: 'self_evaluation', aliases: ['自我评价', '个人评价', '个人总结', '自我介绍', '个人优势'] },
]

function normalizeHeading(line: string): string | undefined {
  const match = line.trim().match(/^(#{1,6})\s+(.+?)\s*#*$/)
  if (!match) return undefined
  return match[2]?.replace(/[：:]/g, '').trim().toLocaleLowerCase()
}

function findSectionType(line: string): SectionType | undefined {
  const heading = normalizeHeading(line)
  if (!heading) return undefined
  return headingAliases.find(({ aliases }) => aliases.some((alias) => alias.toLocaleLowerCase() === heading))?.type
}

function splitEntries(type: SectionType, text: string): string[] {
  const lines = text.split('\n')
  const entries: string[] = []
  let current: string[] = []

  const flush = () => {
    const entry = current.join('\n').trim()
    if (entry) entries.push(entry)
    current = []
  }

  for (const line of lines) {
    const content = line.trim()
    if (!content) {
      if (type === 'work_experience' || type === 'project_experience') flush()
      else if (current.length) current.push('')
      continue
    }
    if ((type === 'work_experience' || type === 'project_experience') && /^[-*+]\s+/.test(content)) {
      current.push(content.replace(/^[-*+]\s+/, '• '))
      continue
    }
    if (current.length && (type === 'work_experience' || type === 'project_experience')) flush()
    current.push(content)
  }
  flush()
  return entries
}

export function parseResume(rawText: string): StructuredResume {
  if (!rawText.trim()) throw new Error('简历内容不能为空')

  const sections: ResumeSection[] = []
  const seenSectionTypes = new Set<SectionType>()
  let unrecognizedSegments: string[] = []
  let activeSection: ResumeSection | undefined
  let unrecognized: string[] = []

  const flushUnrecognized = () => {
    const segment = unrecognized.join('\n').trim()
    if (segment) unrecognizedSegments.push(segment)
    unrecognized = []
  }

  for (const line of rawText.replace(/\r\n?/g, '\n').split('\n')) {
    const sectionType = findSectionType(line)
    if (sectionType) {
      flushUnrecognized()
      seenSectionTypes.add(sectionType)
      activeSection = {
        type: sectionType,
        title: sectionLabels[sectionType],
        order: sections.length,
        entries: [],
      }
      sections.push(activeSection)
      continue
    }

    if (/^\s*#{1,6}\s+/.test(line)) {
      flushUnrecognized()
      activeSection = undefined
      unrecognized.push(line)
    } else if (activeSection) activeSection.entries.push(line)
    else unrecognized.push(line)
  }

  flushUnrecognized()
  for (const section of sections) section.entries = splitEntries(section.type, section.entries.join('\n'))
  if (sections.length === 0 && rawText.trim() && unrecognizedSegments.length === 0) {
    unrecognizedSegments.push(rawText.trim())
  }
  if (sections.length > 0 && unrecognizedSegments.length > 0) {
    unrecognizedSegments = unrecognizedSegments.map((segment) => segment.split('\n').filter((line) => !/^\s*#{1,6}\s+/.test(line)).join('\n').trim()).filter(Boolean)
  }
  for (const sectionType of Object.keys(sectionLabels) as SectionType[]) {
    if (!seenSectionTypes.has(sectionType)) {
      sections.push({ type: sectionType, title: sectionLabels[sectionType], order: sections.length, entries: [] })
    }
  }

  return { rawText, sections, unrecognizedSegments }
}
