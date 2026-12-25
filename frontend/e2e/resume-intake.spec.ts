import { expect, test } from '@playwright/test'
import type { Page, Route } from '@playwright/test'

type ResumeSection = { type: string; title: string; order: number; entries: string[] }
type ResumeRecord = {
  rawText: string
  sections: ResumeSection[]
  unrecognizedSegments: string[]
  parseStatus: 'parsed' | 'parse_failed' | 'not_parsed'
  parseError?: string
  rawRevision: number
  structureRevision: number
  parsedFromRawRevision: number
  isStale: boolean
}

// API route fixture verifies browser interaction and error presentation; real FastAPI/MySQL integration remains a deployment check.
async function useResumeApi(page: Page, options: { failFirstParse?: boolean; failStructuredSave?: boolean } = {}) {
  let saved: ResumeRecord | null = null
  let failNextParse = options.failFirstParse ?? false
  let failStructuredSave = options.failStructuredSave ?? false
  let selectedId = 1
  let structuredSaveCount = 0
  // V1：版本列表由本夹具固定为“存在一份选中版本”，保证录入旅程不落入空状态建版流程
  await page.route('**/api/resume-versions**', async (route: Route) => {
    if (route.request().method() === 'POST' && route.request().url().endsWith('/select')) {
      selectedId = Number(route.request().url().match(/resume-versions\/(\d+)\/select/)?.[1] ?? 1)
      await route.fulfill({ json: { version: { id: selectedId, name: selectedId === 1 ? '测试版本' : '另一版本', job_category: null, target_role: null, industry: null, company: null, is_selected: true, is_blank: selectedId !== 1, is_stale: false, created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00' } } })
      return
    }
    if (route.request().method() === 'GET') {
      await route.fulfill({
        json: {
          versions: [
            {
              id: 1,
              name: '测试版本',
              job_category: null,
              target_role: null,
              industry: null,
              company: null,
              is_selected: selectedId === 1,
              is_blank: saved === null,
              is_stale: saved?.isStale ?? false,
              created_at: '2026-01-01T00:00:00+00:00',
              updated_at: '2026-01-01T00:00:00+00:00',
            },
            { id: 2, name: '另一版本', job_category: null, target_role: null, industry: null, company: null, is_selected: selectedId === 2, is_blank: true, is_stale: false, created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00' },
          ],
          selected_id: selectedId,
        },
      })
      return
    }
    await route.fallback()
  })
  await page.route('**/api/running-tasks**', async (route: Route) => {
    await route.fulfill({ json: { tasks: [], count: 0 } })
  })
  await page.route('**/api/resume/current**', async (route: Route) => {
    const request = route.request()
    if (request.method() === 'GET') { await route.fulfill({ json: { resume: selectedId === 1 ? saved : null } }); return }
    if (request.method() === 'PUT' && request.url().endsWith('/structured')) {
      structuredSaveCount += 1
      if (failStructuredSave) { failStructuredSave = false; await route.fulfill({ status: 500, json: { detail: '模拟保存失败' } }); return }
      const body = request.postDataJSON() as { sections: ResumeSection[] }
      if (saved) saved = { ...saved, sections: body.sections, structureRevision: saved.structureRevision + 1 }
      await route.fulfill({ json: { resume: saved } }); return
    }
    if (request.method() === 'PUT' && request.url().endsWith('/source')) {
      const body = request.postDataJSON() as { raw_text: string }
      if (!body.raw_text.trim()) { await route.fulfill({ status: 422, json: { detail: '简历内容不能为空' } }); return }
      if (saved) {
        const changed = saved.rawText !== body.raw_text
        saved = { ...saved, rawText: body.raw_text, rawRevision: saved.rawRevision + Number(changed), isStale: changed || saved.isStale, parseStatus: changed ? 'not_parsed' : saved.parseStatus }
      }
      await route.fulfill({ json: { resume: saved } }); return
    }
    if (request.method() === 'POST' && request.url().endsWith('/parse-preview')) {
      const body = request.postDataJSON() as { raw_text: string; raw_revision: number; structure_revision: number; staged_import?: boolean }
      await route.fulfill({ json: { resume: { rawText: body.raw_text, sections: parseFixture(body.raw_text), unrecognizedSegments: unrecognizedFixture(body.raw_text), parseStatus: 'parsed', rawRevision: body.raw_revision, structureRevision: body.structure_revision, parsedFromRawRevision: body.raw_revision, isStale: false } } }); return
    }
    if (request.method() === 'PUT' && request.url().endsWith('/replace')) {
      const body = request.postDataJSON() as { raw_text: string; raw_revision: number; structure_revision: number }
      saved = { rawText: body.raw_text, sections: parseFixture(body.raw_text), unrecognizedSegments: unrecognizedFixture(body.raw_text), parseStatus: 'parsed', rawRevision: body.raw_revision + 1, structureRevision: body.structure_revision + 1, parsedFromRawRevision: body.raw_revision + 1, isStale: false }
      await route.fulfill({ json: { resume: saved } }); return
    }
    if (request.method() === 'PUT') {
      const body = request.postDataJSON() as { raw_text: string }
      if (!body.raw_text.trim()) { await route.fulfill({ status: 422, json: { detail: '简历内容不能为空' } }); return }
      saved = { rawText: body.raw_text, sections: parseFixture(body.raw_text), unrecognizedSegments: unrecognizedFixture(body.raw_text), parseStatus: failNextParse ? 'parse_failed' : 'parsed', parseError: failNextParse ? '本次解析失败，可重试。' : undefined, rawRevision: 1, structureRevision: 1, parsedFromRawRevision: failNextParse ? 0 : 1, isStale: failNextParse }
      failNextParse = false
      await route.fulfill({ json: { resume: saved } }); return
    }
    if (request.method() === 'POST') { if (saved) saved = { ...saved, parseStatus: 'parsed', parseError: undefined, isStale: false }; await route.fulfill({ json: { resume: saved } }); return }
    await route.fallback()
  })
  return { getStructuredSaveCount: () => structuredSaveCount }
}

function parseFixture(rawText: string): ResumeSection[] {
  const aliases = new Map<string, string>([
    ['工作经历', 'work_experience'], ['工作经验', 'work_experience'], ['职业经历', 'work_experience'], ['教育经历', 'education'], ['教育背景', 'education'], ['教育', 'education'], ['项目经历', 'project_experience'], ['项目经验', 'project_experience'], ['项目', 'project_experience'], ['个人基础信息', 'personal_info'], ['个人信息', 'personal_info'], ['个人基本信息', 'personal_info'], ['基本信息', 'personal_info'], ['个人资料', 'personal_info'], ['个人简历', 'personal_info'], ['技能清单', 'skills'], ['专业技能', 'skills'], ['技能', 'skills'], ['核心技能', 'skills'], ['自我评价', 'self_evaluation'], ['个人评价', 'self_evaluation'], ['个人总结', 'self_evaluation'], ['自我介绍', 'self_evaluation'], ['个人优势', 'self_evaluation'],
  ])
  const titles: Record<string, string> = { work_experience: '工作经历', education: '教育经历', project_experience: '项目经历', personal_info: '个人基础信息', skills: '技能清单', self_evaluation: '自我评价' }
  const sections: ResumeSection[] = []; let active: ResumeSection | undefined; const unrecognized: string[] = []; let unknown: string[] = []
  const flushUnknown = () => { if (unknown.join('\n').trim()) unrecognized.push(unknown.join('\n').trim()); unknown = [] }
  for (const line of rawText.split(/\r?\n/)) {
    const heading = /^#{1,6}\s+(.+?)\s*#*$/.exec(line.trim())?.[1]?.trim(); const type = heading ? aliases.get(heading) : undefined
    if (type) { flushUnknown(); active = { type, title: titles[type], order: sections.length, entries: [] }; sections.push(active) }
    else if (heading) { flushUnknown(); active = undefined; unknown.push(line) }
    else if (active) active.entries.push(line)
    else unknown.push(line)
  }
  flushUnknown()
  for (const section of sections) { const content = section.entries.join('\n').trim(); section.entries = ['work_experience', 'project_experience'].includes(section.type) ? content.split(/\n\s*\n/).map((entry) => entry.replace(/^[-*+]\s+/gm, '• ').trim()).filter(Boolean) : content ? [content] : [] }
  for (const [type, title] of Object.entries(titles)) if (!sections.some((section) => section.type === type)) sections.push({ type, title, order: sections.length, entries: [] })
  return sections
}

function unrecognizedFixture(rawText: string): string[] {
  const known = new Set(['工作经历', '工作经验', '职业经历', '教育经历', '教育背景', '教育', '项目经历', '项目经验', '项目', '个人基础信息', '个人信息', '个人基本信息', '基本信息', '个人资料', '个人简历', '技能清单', '专业技能', '技能', '核心技能', '自我评价', '个人评价', '个人总结', '自我介绍', '个人优势'])
  const fragments: string[] = []; let pending: string[] = []; const flush = () => { if (pending.join('\n').trim()) fragments.push(pending.join('\n').trim()); pending = [] }
  for (const line of rawText.split(/\r?\n/)) { const heading = /^#{1,6}\s+(.+?)\s*#*$/.exec(line.trim())?.[1]?.trim(); if (heading && known.has(heading)) flush(); else if (heading) { flush(); pending.push(line) } else pending.push(line) }
  flush(); return fragments
}

test('用户粘贴简历后可查看结构化内容和按原文顺序拆分的经历', async ({ page }) => {
  await useResumeApi(page); await page.goto('/'); await expect(page.getByRole('heading', { name: 'OffResume 简历录入' })).toBeVisible()
  await page.getByLabel('原始简历文本').fill('# 张三\n\n## 工作经历\n2021-2023 星河科技｜工程师\n- 负责服务开发\n\n2023-2024 云杉科技｜高级工程师\n- 负责平台维护')
  await page.getByRole('button', { name: /保存并解析/ }).click()
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue(/2021-2023 星河科技｜工程师/)
  await expect(page.getByRole('textbox', { name: '工作经历条目 2' })).toHaveValue(/2023-2024 云杉科技｜高级工程师/)
  await expect(page.getByText('# 张三', { exact: true })).toBeVisible()
})

test('用户可以导入 Markdown 文件并保留文件原文', async ({ page }) => {
  await useResumeApi(page); await page.goto('/'); await page.getByLabel('选择 Markdown 文件').setInputFiles({ name: 'resume.md', mimeType: 'text/markdown', buffer: Buffer.from('## 教育经历\n清华大学｜计算机科学') })
  await expect(page.getByLabel('原始简历文本')).toHaveValue('## 教育经历\n清华大学｜计算机科学'); await page.getByRole('button', { name: /保存并解析/ }).click(); await expect(page.getByText('清华大学｜计算机科学').first()).toBeVisible()
})

test('空白简历不能提交，非空且结构不完整的简历保留为未识别内容', async ({ page }) => {
  await useResumeApi(page); await page.goto('/'); await expect(page.getByRole('button', { name: '保存并解析' })).toBeDisabled(); await page.getByLabel('原始简历文本').fill('熟悉 TypeScript'); await page.getByRole('button', { name: /保存并解析/ }).click(); await expect(page.getByText('熟悉 TypeScript', { exact: true })).toBeVisible(); await expect(page.getByText('尚未保存简历。录入非空内容后即可查看解析结果。')).toBeHidden()
})

test('解析失败时保留原文并允许用户重试', async ({ page }) => {
  await useResumeApi(page, { failFirstParse: true }); await page.goto('/'); const rawText = '## 教育经历\n清华大学｜计算机科学'; await page.getByLabel('原始简历文本').fill(rawText); await page.getByRole('button', { name: /保存并解析/ }).click(); await expect(page.getByRole('alert')).toContainText('本次解析失败'); await expect(page.getByLabel('原始简历文本')).toHaveValue(rawText); await page.getByRole('button', { name: '重试解析' }).click(); await expect(page.getByText('清华大学｜计算机科学').first()).toBeVisible()
})

test('用户可编辑标准模块并自动保存条目增删', async ({ page }) => {
  await useResumeApi(page)
  await page.goto('/')
  await page.getByLabel('原始简历文本').fill('## 工作经历\n星河科技｜工程师\n• 负责服务开发\n\n云杉科技｜工程师\n• 维护平台')
  await page.getByRole('button', { name: '保存并解析' }).click()
  const firstEntry = page.getByRole('textbox', { name: '工作经历条目 1' })
  await firstEntry.fill('星河科技｜高级工程师\n• 负责服务开发')
  await page.waitForTimeout(400)
  await expect(firstEntry).toHaveValue('星河科技｜高级工程师\n• 负责服务开发')
  await page.getByRole('button', { name: '删除工作经历条目 2' }).click()
  await page.waitForTimeout(400)
  await page.getByRole('button', { name: '新增工作经历条目' }).click()
  await expect(page.getByRole('textbox', { name: '工作经历条目 2' })).toBeVisible()
  await page.getByRole('textbox', { name: '工作经历条目 2' }).fill('新公司｜工程师')
  await page.waitForTimeout(400)
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue('星河科技｜高级工程师\n• 负责服务开发')
  await expect(page.getByRole('textbox', { name: '工作经历条目 2' })).toHaveValue('新公司｜工程师')
})

test('切换版本前会保存结构化简历的待提交编辑', async ({ page }) => {
  const fixture = await useResumeApi(page)
  await page.goto('/')
  await page.getByLabel('原始简历文本').fill('## 工作经历\n旧版本原始内容')
  await page.getByRole('button', { name: '保存并解析' }).click()
  const oldEntry = page.getByRole('textbox', { name: '工作经历条目 1' })
  await oldEntry.fill('旧版本刚编辑的内容')

  await page.getByTestId('versions-button').click()
  const dialog = page.getByRole('dialog', { name: '简历版本', exact: true })
  await dialog.getByRole('listitem').filter({ hasText: '另一版本' }).getByRole('button', { name: /切换/ }).click()
  await expect(page.getByLabel('原始简历文本')).toHaveValue('')
  expect(fixture.getStructuredSaveCount()).toBe(1)
  await dialog.getByRole('listitem').filter({ hasText: '测试版本' }).getByRole('button', { name: /切换/ }).click()
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue('旧版本刚编辑的内容')
})

test('自动保存失败时保留未保存草稿并提供复制提示', async ({ page }) => {
  await useResumeApi(page, { failStructuredSave: true })
  await page.goto('/')
  await page.getByLabel('原始简历文本').fill('## 工作经历\n星河科技｜工程师')
  await page.getByRole('button', { name: '保存并解析' }).click()
  const draft = '星河科技｜高级工程师'
  await page.getByRole('textbox', { name: '工作经历条目 1' }).fill(draft)
  await expect(page.getByText(/编辑草稿尚未保存/)).toBeVisible()
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue(draft)
  await page.getByRole('button', { name: '复制未保存草稿' }).click()
  await expect(page.getByRole('alert')).toContainText('未保存草稿')
})

test('原始文本修改会锁定旧结构，重解析先预览并经确认后替换', async ({ page }) => {
  await useResumeApi(page); await page.goto('/'); await page.getByLabel('原始简历文本').fill('## 工作经历\n旧公司｜工程师'); await page.getByRole('button', { name: '保存并解析' }).click(); await page.getByRole('textbox', { name: '原始简历文本' }).fill('## 工作经历\n新公司｜产品经理'); await expect(page.getByText('原始简历文本已修改。当前结构化内容已过期，只能查看；预览并确认重解析后才会替换。')).toBeVisible(); await expect(page.getByRole('region', { name: '结构化简历' }).locator('span').filter({ hasText: '旧公司｜工程师' })).toBeVisible(); await page.getByRole('button', { name: '预览并重新解析' }).click(); await expect(page.getByRole('dialog', { name: '确认重新解析' })).toBeVisible(); await expect(page.getByRole('dialog').getByText('新公司｜产品经理').first()).toBeVisible(); await page.getByRole('button', { name: '取消' }).click(); await expect(page.getByRole('region', { name: '结构化简历' }).locator('span').filter({ hasText: '旧公司｜工程师' })).toBeVisible(); await page.getByRole('button', { name: '预览并重新解析' }).click(); await page.getByRole('button', { name: '确认重新解析' }).click(); await expect(page.getByRole('region', { name: '结构化简历' }).getByText('新公司｜产品经理')).toBeVisible(); await expect(page.getByText('原始简历文本已修改。当前结构化内容已过期，只能查看；预览并确认重解析后才会替换。')).toBeHidden()
})

test('导入简历先预览再确认，取消时保留现有内容', async ({ page }) => {
  await useResumeApi(page)
  await page.goto('/')
  await page.getByLabel('原始简历文本').fill('## 工作经历\n现有公司｜工程师')
  await page.getByRole('button', { name: '保存并解析' }).click()
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue('现有公司｜工程师')
  page.once('dialog', (dialog) => dialog.accept())
  await page.getByLabel('选择 Markdown 文件').setInputFiles({ name: 'replacement.md', mimeType: 'text/markdown', buffer: Buffer.from('## 工作经历\n新公司｜设计师') })
  await expect(page.getByRole('dialog', { name: '确认替换当前简历' })).toBeVisible()
  await expect(page.getByRole('dialog').getByText('新公司｜设计师').first()).toBeVisible()
  await page.getByRole('button', { name: '取消' }).click()
  await expect(page.getByRole('textbox', { name: '原始简历文本' })).toHaveValue('## 工作经历\n现有公司｜工程师')
  await expect(page.getByRole('region', { name: '结构化简历' }).getByText('现有公司｜工程师')).toBeVisible()
})
