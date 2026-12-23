import { expect, test } from '@playwright/test'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'
import type { Page, Route } from '@playwright/test'
import { readFileSync } from 'node:fs'

// 工单 06 导出旅程：下载事件 + 文件内容里的来源/版本标识。
// 纯前端 Blob 导出（txt/md）与后端 PDF/DOCX 端点均用 route 拦截固定，
// 不依赖真实后端数据；本文件按并行约定只书写、不运行（pending e2e）。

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

type ResultKind = 'current' | 'full' | 'entry' | 'diagnosis' | 'stale'

const CURRENT_RESUME: ResumeRecord = {
  rawText: '## 工作经历\n\n星河科技｜工程师\n- 负责服务开发\n\n证书：PMP',
  sections: [
    { type: 'education', title: '教育经历', order: 0, entries: ['星河大学｜计算机科学与技术｜2018-2022'] },
    { type: 'work_experience', title: '工作经历', order: 1, entries: ['星河科技｜工程师\n- 负责服务开发'] },
    { type: 'skills', title: '技能清单', order: 2, entries: [] },
  ],
  unrecognizedSegments: ['证书：PMP'],
  parseStatus: 'parsed',
  rawRevision: 3,
  structureRevision: 2,
  parsedFromRawRevision: 3,
  isStale: false,
}

const FULL_RECORD = {
  id: 'rec-full-1',
  task_id: 'task-full-1',
  type: 'full_resume_polish',
  title: '全文润色 · 全部模块',
  created_at: '2026-06-01T10:00:00+00:00',
  raw_revision: 3,
  structure_revision: 2,
  scope: '当前结构化简历全文',
  input_snapshot: {},
  output: '## 工作经历\n\n星河科技｜工程师\n- 润色后的服务开发描述',
  config_revision: 1,
  resume_id: 1,
  resume_name: '导出测试版本',
}

const ENTRY_RECORD = {
  id: 'rec-entry-1',
  task_id: 'task-entry-1',
  type: 'entry_optimization',
  title: '单条经历优化 · 工作经历 · 条目 1',
  created_at: '2026-06-01T11:00:00+00:00',
  raw_revision: 3,
  structure_revision: 2,
  scope: '工作经历 · 条目 1',
  input_snapshot: { entry_text: '星河科技｜工程师', section_type: 'work_experience', entry_index: 0 },
  output: '星河科技｜资深工程师\n- 单条优化后的描述',
  config_revision: 1,
  resume_id: 1,
  resume_name: '导出测试版本',
}

const DIAGNOSIS_RECORD = {
  id: 'rec-diag-1',
  task_id: 'task-diag-1',
  type: 'resume_diagnosis',
  title: '全文诊断 · 全部模块',
  created_at: '2026-06-01T12:00:00+00:00',
  raw_revision: 3,
  structure_revision: 2,
  scope: '当前结构化简历全文',
  input_snapshot: {},
  diagnosis: {
    dimensions: [{ key: 'format', name: '格式规范', score: 80, evidence: ['章节齐全'], basis: '检测依据' }],
    overall_score: 80,
    issues: [{ priority: 'high', location: '工作经历', problem: '时间格式不统一', reason: '原因', suggestion: '建议' }],
    disclaimer: '仅供自查',
  },
  config_revision: 1,
  resume_id: 1,
  resume_name: '导出测试版本',
}

async function stubResultsApi(page: Page, kind: ResultKind) {
  const records = kind === 'full' || kind === 'entry' || kind === 'diagnosis'
    ? [kind === 'full' ? FULL_RECORD : kind === 'entry' ? ENTRY_RECORD : DIAGNOSIS_RECORD]
    : []
  await page.route('**/api/resume-versions**', (route: Route) =>
    route.fulfill({
      json: {
        versions: [{
          id: 1, name: '导出测试版本', job_category: null, target_role: null, industry: null, company: null,
          is_selected: true, is_blank: false, is_stale: kind === 'stale',
          created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
        }],
        selected_id: 1,
      },
    }))
  await page.route('**/api/running-tasks**', (route: Route) => route.fulfill({ json: { tasks: [], count: 0 } }))
  await page.route('**/api/results**', (route: Route) =>
    route.fulfill({ json: { records, resume_id: 1, resume_name: '导出测试版本' } }))
  await page.route('**/api/resume/current**', (route: Route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const resume = kind === 'stale'
      ? { ...CURRENT_RESUME, isStale: true, parsedFromRawRevision: 1, parseStatus: 'parsed' }
      : CURRENT_RESUME
    return route.fulfill({ json: { resume } })
  })
  await page.route('**/api/optimization-records/**', (route: Route) => {
    const id = new URL(route.request().url()).pathname.split('/').pop()
    const record = id === ENTRY_RECORD.id ? ENTRY_RECORD : FULL_RECORD
    return route.fulfill({ json: { record } })
  })
  await page.route('**/api/diagnosis-records/**', (route: Route) =>
    route.fulfill({ json: { record: DIAGNOSIS_RECORD } }))
}

async function readDownload(page: Page, click: () => Promise<void>) {
  const downloadPromise = page.waitForEvent('download')
  await click()
  const download = await downloadPromise
  const filePath = await download.path()
  return { name: download.suggestedFilename(), body: readFileSync(filePath, 'utf8') }
}

// 作用域选择器：页面级查询会与工单 01 的头部「当前简历版本：…」文案及
// 导航「查看跨版本运行任务」按钮产生子串/严格模式冲突，一律收敛到各自容器。
const exportPanel = (page: Page) => page.getByRole('region', { name: '全文来源操作' })
const recordList = (page: Page) => page.getByRole('region', { name: '结果记录列表' })

// 首个用例会撞上 vite 冷启动：/results 是路由级懒加载 chunk，'load' 事件
// 不含它，expect 默认 5s 可能早于挂载完成。统一先等导出面板挂载再断言。
async function gotoResults(page: Page) {
  await page.goto('/results')
  await expect(exportPanel(page)).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
}

test('当前结构化简历导出纯文本：下载结果含来源与版本，模块与未识别内容保序', async ({ page }) => {
  await stubResultsApi(page, 'current')
  await gotoResults(page)

  // 导出前显示所选来源与简历版本（收敛到导出面板，避开头部「当前简历版本」文案）
  await expect(exportPanel(page).getByText('来源：当前结构化简历')).toBeVisible()
  await expect(exportPanel(page).getByText('简历版本：导出测试版本')).toBeVisible()

  await page.getByLabel('导出格式').selectOption('text')
  const { name, body } = await readDownload(page, () => page.getByRole('button', { name: '导出', exact: true }).click())

  expect(name).toBe('offresume-current-resume.txt')
  expect(body).toContain('来源：当前结构化简历')
  expect(body).toContain('简历版本：导出测试版本')
  const education = body.indexOf('教育经历')
  const work = body.indexOf('工作经历')
  const skills = body.indexOf('技能清单')
  const unrecognized = body.indexOf('未识别内容')
  expect(education).toBeGreaterThan(-1)
  expect(work).toBeGreaterThan(education)
  expect(unrecognized).toBeGreaterThan(work)
  expect(skills).toBe(-1) // 空模块不导出
  expect(body).toContain('星河大学｜计算机科学与技术｜2018-2022')
  expect(body).toContain('证书：PMP')
  // 结果提示也显示来源与版本
  await expect(page.getByRole('status').filter({ hasText: '已导出来源' })).toContainText('简历版本：导出测试版本')
})

test('当前结构化简历导出 Markdown：文件头带来源与版本', async ({ page }) => {
  await stubResultsApi(page, 'current')
  await gotoResults(page)

  await page.getByLabel('导出格式').selectOption('markdown')
  const { name, body } = await readDownload(page, () => page.getByRole('button', { name: '导出', exact: true }).click())

  expect(name).toBe('offresume-current-resume.md')
  expect(body.startsWith('来源：当前结构化简历\n简历版本：导出测试版本')).toBe(true)
  expect(body).toContain('## 工作经历')
})

test('当前结构化简历导出 PDF：请求参数与下载文件', async ({ page }) => {
  await stubResultsApi(page, 'current')
  const exportRequests: unknown[] = []
  await page.route('**/api/exports/resume-document', async (route: Route) => {
    exportRequests.push(route.request().postDataJSON())
    await route.fulfill({
      status: 200,
      contentType: 'application/pdf',
      headers: { 'content-disposition': 'attachment; filename="offresume-current-resume.pdf"' },
      body: Buffer.from('%PDF-1.4 stub export'),
    })
  })
  await gotoResults(page)

  await page.getByLabel('导出格式').selectOption('pdf')
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出', exact: true }).click()
  const download = await downloadPromise

  expect(download.suggestedFilename()).toBe('offresume-current-resume.pdf')
  expect(exportRequests).toEqual([{ format: 'pdf', source: 'current_resume', record_id: undefined }])
  await expect(page.getByRole('status').filter({ hasText: '已导出来源' })).toContainText('当前结构化简历')
})

test('当前结构化简历导出 Word：请求参数与下载文件', async ({ page }) => {
  await stubResultsApi(page, 'current')
  const exportRequests: unknown[] = []
  await page.route('**/api/exports/resume-document', async (route: Route) => {
    exportRequests.push(route.request().postDataJSON())
    await route.fulfill({
      status: 200,
      contentType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      body: Buffer.from('PK stub docx'),
    })
  })
  await gotoResults(page)

  await page.getByLabel('导出格式').selectOption('docx')
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出', exact: true }).click()
  const download = await downloadPromise

  expect(download.suggestedFilename()).toBe('offresume-current-resume.docx')
  expect(exportRequests).toEqual([{ format: 'docx', source: 'current_resume', record_id: undefined }])
})

test('选择全文优化记录后导出：请求携带记录 ID，文件头显示记录来源与版本', async ({ page }) => {
  await stubResultsApi(page, 'full')
  const exportRequests: unknown[] = []
  await page.route('**/api/exports/resume-document', async (route: Route) => {
    exportRequests.push(route.request().postDataJSON())
    await route.fulfill({
      status: 200,
      contentType: 'application/pdf',
      body: Buffer.from('%PDF-1.4 stub'),
    })
  })
  await gotoResults(page)

  await page.getByLabel('内容来源').selectOption(FULL_RECORD.id)
  await expect(exportPanel(page).getByText('来源：全文润色 · 全部模块')).toBeVisible()
  await expect(exportPanel(page).getByText('简历版本：导出测试版本')).toBeVisible()

  await page.getByLabel('导出格式').selectOption('pdf')
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出', exact: true }).click()
  await downloadPromise

  expect(exportRequests).toEqual([
    { format: 'pdf', source: 'full_optimization', record_id: FULL_RECORD.id },
  ])
  await expect(page.getByRole('status').filter({ hasText: '已导出来源' })).toContainText('全文润色 · 全部模块')
})

test('全文优化记录导出 Markdown：内容为记录输出且带来源与版本文件头', async ({ page }) => {
  await stubResultsApi(page, 'full')
  await gotoResults(page)

  await page.getByLabel('内容来源').selectOption(FULL_RECORD.id)
  await page.getByLabel('导出格式').selectOption('markdown')
  const { name, body } = await readDownload(page, () => page.getByRole('button', { name: '导出', exact: true }).click())

  expect(name).toBe('offresume-full-optimization.md')
  expect(body).toContain('来源：全文润色 · 全部模块')
  expect(body).toContain('简历版本：导出测试版本')
  expect(body).toContain('润色后的服务开发描述')
})

test('单条优化记录详情导出仅纯文本/Markdown，且只输出该条内容', async ({ page }) => {
  await stubResultsApi(page, 'entry')
  await gotoResults(page)

  // 收敛到记录列表：页面级「查看」会同时命中导航的「查看跨版本运行任务」
  await recordList(page).getByRole('button', { name: '查看' }).click()
  const detail = page.getByRole('region', { name: '结果详情' })
  await expect(detail.getByText('简历版本：导出测试版本')).toBeVisible()

  const formatSelect = detail.getByLabel('详情导出格式')
  await expect(formatSelect).toBeVisible()
  const options = await formatSelect.locator('option').allTextContents()
  expect(options).toEqual(['Markdown', '纯文本'])
  expect(options.join(' ')).not.toContain('PDF')
  expect(options.join(' ')).not.toContain('Word')

  await formatSelect.selectOption('markdown')
  const { name, body } = await readDownload(page, () => detail.getByRole('button', { name: '导出此条' }).click())

  expect(name).toBe('offresume-single-entry.md')
  expect(body).toContain('来源：单条经历优化 · 工作经历 · 条目 1')
  expect(body).toContain('简历版本：导出测试版本')
  expect(body).toContain('单条优化后的描述')
  expect(body).not.toContain('星河大学') // 不拼入完整简历
})

test('诊断记录详情不提供复制与导出', async ({ page }) => {
  await stubResultsApi(page, 'diagnosis')
  await gotoResults(page)

  await recordList(page).getByRole('button', { name: '查看' }).click()
  const detail = page.getByRole('region', { name: '结果详情' })
  await expect(detail.getByText('诊断记录只查看，不提供复制或导出。')).toBeVisible()
  await expect(detail.getByRole('button', { name: /复制/ })).toHaveCount(0)
  await expect(detail.getByRole('button', { name: /导出/ })).toHaveCount(0)
})

test('过期结构化内容不能作为导出来源', async ({ page }) => {
  await stubResultsApi(page, 'stale')
  await gotoResults(page)

  await expect(exportPanel(page).getByRole('alert')).toContainText('已过期')
  await expect(exportPanel(page).getByRole('button', { name: '导出', exact: true })).toHaveCount(0)
  await expect(exportPanel(page).getByRole('button', { name: '复制全文' })).toHaveCount(0)
})

test('未保存草稿可导出且明确标注未保存状态与版本', async ({ page }) => {
  await stubResultsApi(page, 'current')
  // 录入页：保存失败 → 未保存草稿横幅
  await page.route('**/api/resume/current**', async (route: Route) => {
    if (route.request().method() === 'GET') {
      return route.fulfill({ json: { resume: CURRENT_RESUME } })
    }
    if (route.request().method() === 'PUT' && route.request().url().endsWith('/structured')) {
      return route.fulfill({ status: 500, json: { detail: '模拟保存失败' } })
    }
    return route.fallback()
  })
  await page.goto('/')

  // 修改一个条目触发防抖自动保存并失败
  const entry = page.getByRole('textbox', { name: '工作经历条目 1' })
  await entry.fill('星河科技｜工程师（未保存的修改）')
  await expect(page.getByText('编辑草稿尚未保存')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  await page.getByLabel('草稿导出格式').selectOption('text')
  const { name, body } = await readDownload(page, () => page.getByRole('button', { name: '导出草稿' }).click())

  expect(name).toBe('offresume-unsaved-draft.txt')
  expect(body.startsWith('【未保存草稿】')).toBe(true)
  expect(body).toContain('来源：当前结构化简历')
  expect(body).toContain('简历版本：导出测试版本')
  expect(body).toContain('未保存的修改')
  await expect(page.getByText('已导出未保存草稿')).toBeVisible()
})
