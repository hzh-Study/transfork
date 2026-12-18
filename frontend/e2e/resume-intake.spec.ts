import { expect, test } from '@playwright/test'
import type { Page, Route } from '@playwright/test'

type ResumeSection = { type: string; title: string; order: number; entries: string[] }
type ResumeRecord = {
  rawText: string
  sections: ResumeSection[]
  unrecognizedSegments: string[]
  parseStatus: 'parsed' | 'parse_failed'
  parseError?: string
}

// API-only fixture controls persistence and parse outcomes; browser interaction still goes through the full Vue app.
async function useResumeApi(page: Page, options: { failFirstParse?: boolean } = {}) {
  let saved: ResumeRecord | null = null
  let failNextParse = options.failFirstParse ?? false

  await page.route('**/api/resume/current**', async (route: Route) => {
    const request = route.request()
    if (request.method() === 'GET') {
      await route.fulfill({ json: { resume: saved } })
      return
    }
    if (request.method() === 'PUT') {
      const body = request.postDataJSON() as { raw_text: string }
      if (!body.raw_text.trim()) {
        await route.fulfill({ status: 422, json: { detail: '简历内容不能为空' } })
        return
      }
      saved = {
        rawText: body.raw_text,
        sections: parseFixture(body.raw_text),
        unrecognizedSegments: unrecognizedFixture(body.raw_text),
        parseStatus: failNextParse ? 'parse_failed' : 'parsed',
        ...(failNextParse ? { parseError: '本次解析失败，可重试。' } : {}),
      }
      failNextParse = false
      await route.fulfill({ json: { resume: saved } })
      return
    }
    if (request.method() === 'POST') {
      if (saved) saved = { ...saved, parseStatus: 'parsed', parseError: undefined }
      await route.fulfill({ json: { resume: saved } })
      return
    }
    await route.fallback()
  })
}

function parseFixture(rawText: string): ResumeSection[] {
  const labels = new Map([
    ['工作经历', 'work_experience'],
    ['教育经历', 'education'],
    ['项目经历', 'project_experience'],
    ['个人基础信息', 'personal_info'],
    ['个人信息', 'personal_info'],
    ['个人基本信息', 'personal_info'],
    ['基本信息', 'personal_info'],
    ['个人资料', 'personal_info'],
    ['个人简历', 'personal_info'],
    ['技能清单', 'skills'],
    ['专业技能', 'skills'],
    ['技能', 'skills'],
    ['核心技能', 'skills'],
    ['自我评价', 'self_evaluation'],
    ['个人评价', 'self_evaluation'],
    ['个人总结', 'self_evaluation'],
    ['自我介绍', 'self_evaluation'],
    ['个人优势', 'self_evaluation'],
    ['教育背景', 'education'],
    ['项目经验', 'project_experience'],
    ['工作经验', 'work_experience'],
    ['职业经历', 'work_experience'],
    ['工作经验及职责', 'work_experience'],
    ['教育', 'education'],
    ['项目', 'project_experience'],
  ])
  const sections: ResumeSection[] = []
  let active: ResumeSection | undefined
  for (const line of rawText.split(/\r?\n/)) {
    const heading = /^#{1,6}\s+(.+?)\s*#*$/.exec(line.trim())?.[1]?.trim()
    const type = heading ? labels.get(heading) : undefined
    if (type) {
      active = { type, title: heading!, order: sections.length, entries: [] }
      sections.push(active)
    } else if (active) active.entries.push(line)
  }
  for (const section of sections) {
    const content = section.entries.join('\n').trim()
    section.entries = ['work_experience', 'project_experience'].includes(section.type)
      ? content.split(/\n\s*\n/).map((entry) => entry.replace(/^[-*+]\s+/gm, '• ').trim()).filter(Boolean)
      : content ? [content] : []
  }
  return sections
}

function unrecognizedFixture(rawText: string): string[] {
  const recognized = new Set(['工作经历', '教育经历', '项目经历', '个人基础信息', '个人信息', '技能清单', '自我评价'])
  const fragments: string[] = []
  let pending: string[] = []
  const flush = () => {
    const value = pending.join('\n').trim()
    if (value) fragments.push(value)
    pending = []
  }
  for (const line of rawText.split(/\r?\n/)) {
    const heading = /^#{1,6}\s+(.+?)\s*#*$/.exec(line.trim())?.[1]?.trim()
    if (heading && recognized.has(heading)) flush()
    else if (heading) {
      flush()
      pending.push(line)
    } else if (!/^#{1,6}\s+/.test(line)) pending.push(line)
  }
  flush()
  return fragments
}

test('用户粘贴简历后可查看结构化内容和按原文顺序拆分的经历', async ({ page }) => {
  await useResumeApi(page)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'OffResume 简历录入' })).toBeVisible()
  await page.getByLabel('原始简历文本').fill(
    '# 张三\n\n## 工作经历\n2021-2023 星河科技｜工程师\n- 负责服务开发\n\n2023-2024 云杉科技｜高级工程师\n- 负责平台维护',
  )
  await page.getByRole('button', { name: /保存并解析/ }).click()

  await expect(page.getByText('结构化简历', { exact: true })).toBeVisible()
  await expect(page.getByRole('listitem').nth(0)).toContainText('2021-2023 星河科技｜工程师')
  await expect(page.getByRole('listitem').nth(1)).toContainText('2023-2024 云杉科技｜高级工程师')
  await expect(page.getByText('# 张三', { exact: true })).toBeVisible()
})

test('用户可以导入 Markdown 文件并保留文件原文', async ({ page }) => {
  await useResumeApi(page)
  await page.goto('/')
  await page.getByLabel('选择 Markdown 文件').setInputFiles({
    name: 'resume.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('## 教育经历\n清华大学｜计算机科学'),
  })
  await expect(page.getByLabel('原始简历文本')).toHaveValue('## 教育经历\n清华大学｜计算机科学')
  await page.getByRole('button', { name: /保存并解析/ }).click()
  await expect(page.getByText('清华大学｜计算机科学').first()).toBeVisible()
})

test('空白简历不能提交，非空且结构不完整的简历保留为未识别内容', async ({ page }) => {
  await useResumeApi(page)
  await page.goto('/')
  await expect(page.getByRole('button', { name: '保存并解析' })).toBeDisabled()
  await page.getByLabel('原始简历文本').fill('熟悉 TypeScript')
  await page.getByRole('button', { name: /保存并解析/ }).click()
  await expect(page.getByText('熟悉 TypeScript', { exact: true })).toBeVisible()
  await expect(page.getByText('尚未保存简历。录入非空内容后即可查看解析结果。')).toBeHidden()
})

test('解析失败时保留原文并允许用户重试', async ({ page }) => {
  await useResumeApi(page, { failFirstParse: true })
  await page.goto('/')
  const rawText = '## 教育经历\n清华大学｜计算机科学'
  await page.getByLabel('原始简历文本').fill(rawText)
  await page.getByRole('button', { name: /保存并解析/ }).click()
  await expect(page.getByRole('alert')).toContainText('本次解析失败')
  await expect(page.getByLabel('原始简历文本')).toHaveValue(rawText)
  await page.getByRole('button', { name: '重试解析' }).click()
  await expect(page.getByText('清华大学｜计算机科学').first()).toBeVisible()
})
