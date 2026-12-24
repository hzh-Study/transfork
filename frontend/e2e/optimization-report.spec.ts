import { expect, test } from '@playwright/test'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'
import type { Page, Route } from '@playwright/test'
import { readFileSync } from 'node:fs'

// 工单 13 导出完整优化报告的用户旅程：选择全文优化记录、可选同版本诊断、
// 缺诊断与无写入修改两种状态、范围排除（单条经历/ATS/匹配/其他记录不进报告）、
// 下载文件内容断言。数据经 route 拦截固定，不依赖真实后端数据；
// 本文件按并行约定只书写、不运行（pending e2e），由 merger 统一执行。
// PDF 必需章节与范围排除的真实内容契约由
// backend/tests/test_optimization_report_export.py 在独立库验收。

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

const CURRENT_RESUME: ResumeRecord = {
  rawText: '## 工作经历\n\n星河科技｜工程师\n- 负责服务开发',
  sections: [
    { type: 'education', title: '教育经历', order: 0, entries: ['星河大学｜计算机科学与技术｜2018-2022'] },
    { type: 'work_experience', title: '工作经历', order: 1, entries: ['星河科技｜工程师\n- 负责服务开发'] },
    { type: 'skills', title: '技能清单', order: 2, entries: [] },
  ],
  unrecognizedSegments: [],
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
  output: '## 工作经历\n\n星河科技｜资深工程师\n- 润色后的服务开发描述',
  config_revision: 1,
  resume_id: 1,
  resume_name: '报告验收版本',
}

// 单条经历优化记录：不得出现在报告来源选项里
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
  output: '星河科技｜资深工程师',
  config_revision: 1,
  resume_id: 1,
  resume_name: '报告验收版本',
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
  resume_name: '报告验收版本',
}

/** 后端返回的报告 PDF 桩：含必需章节标记与两种状态文案，便于下载内容断言。 */
function reportPdfStub(options: { withDiagnosis: boolean; withWrittenModifications: boolean }): Buffer {
  const parts = [
    '%PDF-1.4 stub optimization report',
    '来源：完整优化报告',
    '简历版本：报告验收版本',
    '操作范围：当前结构化简历全文',
    '岗位类别：后端开发',
    '优化强度：深度',
    '建议处理状态',
    '实际写入修改',
    options.withWrittenModifications ? '星河科技｜资深工程师' : '暂无已写入修改',
    options.withDiagnosis ? '关联诊断 综合分：80' : '没有相关诊断',
    '%%EOF',
  ]
  return Buffer.from(parts.join('\n'), 'utf8')
}

type ReportKind = 'with-diagnosis' | 'without-diagnosis' | 'no-written-modifications'

async function stubResultsApi(page: Page, kind: ReportKind) {
  const records = kind === 'without-diagnosis' || kind === 'no-written-modifications'
    ? [FULL_RECORD, ENTRY_RECORD]
    : [FULL_RECORD, ENTRY_RECORD, DIAGNOSIS_RECORD]
  await page.route('**/api/resume-versions**', (route: Route) =>
    route.fulfill({
      json: {
        versions: [{
          id: 1, name: '报告验收版本', job_category: null, target_role: null, industry: null, company: null,
          is_selected: true, is_blank: false, is_stale: false,
          created_at: '2026-01-01T00:00:00+00:00', updated_at: '2026-01-01T00:00:00+00:00',
        }],
        selected_id: 1,
      },
    }))
  await page.route('**/api/running-tasks**', (route: Route) => route.fulfill({ json: { tasks: [], count: 0 } }))
  await page.route('**/api/results**', (route: Route) =>
    route.fulfill({ json: { records, resume_id: 1, resume_name: '报告验收版本' } }))
  await page.route('**/api/resume/current**', (route: Route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    return route.fulfill({ json: { resume: CURRENT_RESUME } })
  })
}

type ReportRequest = { record_id?: string; diagnosis_record_id?: string; format?: string }

async function stubReportExport(page: Page, kind: ReportKind) {
  const requests: ReportRequest[] = []
  await page.route('**/api/exports/optimization-report', async (route: Route) => {
    requests.push(route.request().postDataJSON() as ReportRequest)
    await route.fulfill({
      status: 200,
      contentType: 'application/pdf',
      headers: { 'content-disposition': 'attachment; filename="offresume-optimization-report.pdf"' },
      body: reportPdfStub({
        withDiagnosis: kind === 'with-diagnosis',
        withWrittenModifications: kind !== 'no-written-modifications',
      }),
    })
  })
  return requests
}

async function readDownload(page: Page, click: () => Promise<void>) {
  const downloadPromise = page.waitForEvent('download')
  await click()
  const download = await downloadPromise
  const filePath = await download.path()
  return { name: download.suggestedFilename(), body: readFileSync(filePath) }
}

const reportPanel = (page: Page) => page.getByRole('region', { name: '完整优化报告' })

async function gotoResults(page: Page) {
  await page.goto('/results')
  await expect(reportPanel(page)).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
}

test('选择全文优化记录并附带诊断导出报告：请求只带所选记录，下载文件为 PDF', async ({ page }) => {
  await stubResultsApi(page, 'with-diagnosis')
  const requests = await stubReportExport(page, 'with-diagnosis')
  await gotoResults(page)

  // 来源只列全文优化记录：单条经历优化不出现
  const sourceSelect = page.getByTestId('report-source-select')
  const sourceOptions = await sourceSelect.locator('option').allTextContents()
  expect(sourceOptions.join(' ')).toContain('全文润色 · 全部模块')
  expect(sourceOptions.join(' ')).not.toContain('单条经历优化')

  await sourceSelect.selectOption(FULL_RECORD.id)
  const diagnosisSelect = page.getByTestId('report-diagnosis-select')
  // 原生 option 在关闭的 <select> 内不满足 Playwright 可见性语义（恒 hidden），
  // 改断言：「不附带诊断」选项存在、且是默认选中值；随后 selectOption 选中诊断
  // 即验证同一用户可见行为——该选择存在且可被选择
  await expect(diagnosisSelect).toHaveValue('')
  const diagnosisOptions = await diagnosisSelect.locator('option').allTextContents()
  expect(diagnosisOptions.join(' ')).toContain('不附带诊断')
  await diagnosisSelect.selectOption(DIAGNOSIS_RECORD.id)
  await expect(diagnosisSelect).toHaveValue(DIAGNOSIS_RECORD.id)

  const { name, body } = await readDownload(page, () => page.getByTestId('export-report').click())

  expect(name).toBe('offresume-optimization-report.pdf')
  expect(requests).toEqual([
    { record_id: FULL_RECORD.id, diagnosis_record_id: DIAGNOSIS_RECORD.id, format: 'pdf' },
  ])
  // 载荷只含所选记录与格式：不携带 ATS/匹配/岗位目标等范围外参数
  expect(Object.keys(requests[0]).sort()).toEqual(['diagnosis_record_id', 'format', 'record_id'])
  expect(body.subarray(0, 5).toString('latin1')).toBe('%PDF-')
  const text = body.toString('utf8')
  expect(text).toContain('来源：完整优化报告')
  expect(text).toContain('简历版本：报告验收版本')
  expect(text).toContain('关联诊断')
  expect(text).toContain('星河科技｜资深工程师') // 桩按 kind 组装，此处断言下载链路保真
  await expect(page.getByRole('status').filter({ hasText: '已导出完整优化报告' })).toContainText('简历版本：报告验收版本')
})

test('不附带诊断仍可导出：请求不带诊断参数，文件说明没有相关诊断', async ({ page }) => {
  await stubResultsApi(page, 'without-diagnosis')
  const requests = await stubReportExport(page, 'without-diagnosis')
  await gotoResults(page)

  await page.getByTestId('report-source-select').selectOption(FULL_RECORD.id)
  // 默认即「不附带诊断」，保持不变
  await expect(page.getByTestId('report-diagnosis-select')).toHaveValue('')

  const { name, body } = await readDownload(page, () => page.getByTestId('export-report').click())

  expect(name).toBe('offresume-optimization-report.pdf')
  expect(requests).toEqual([{ record_id: FULL_RECORD.id, format: 'pdf' }])
  expect(body.toString('utf8')).toContain('没有相关诊断')
  expect(body.toString('utf8')).not.toContain('关联诊断 综合分')
})

test('没有已写入修改的状态仍可导出并明确说明', async ({ page }) => {
  await stubResultsApi(page, 'no-written-modifications')
  await stubReportExport(page, 'no-written-modifications')
  await gotoResults(page)

  await page.getByTestId('report-source-select').selectOption(FULL_RECORD.id)
  const { name, body } = await readDownload(page, () => page.getByTestId('export-report').click())

  expect(name).toBe('offresume-optimization-report.pdf')
  const text = body.toString('utf8')
  expect(text).toContain('暂无已写入修改')
  expect(text).toContain('建议处理状态')
})

test('未选择报告来源时不能导出', async ({ page }) => {
  await stubResultsApi(page, 'with-diagnosis')
  await stubReportExport(page, 'with-diagnosis')
  await gotoResults(page)

  await expect(page.getByTestId('export-report')).toBeDisabled()
})

test('范围排除：报告来源不提供单条经历优化与其他记录类型', async ({ page }) => {
  await stubResultsApi(page, 'with-diagnosis')
  const requests = await stubReportExport(page, 'with-diagnosis')
  await gotoResults(page)

  const sourceSelect = page.getByTestId('report-source-select')
  const values = await sourceSelect.locator('option').evaluateAll((options) =>
    options.map((option) => (option as HTMLOptionElement).value),
  )
  // 只有占位项与全文优化记录：单条经历优化、诊断记录都不能作为报告来源
  expect(values).toEqual(['', FULL_RECORD.id])

  await sourceSelect.selectOption(FULL_RECORD.id)
  // 先注册再点击：click 返回时 download 可能已触发，后注册会永久错过事件
  // （本文件 readDownload 同款；全库其余 8 处均为先注册写法）
  const downloadPromise = page.waitForEvent('download')
  await page.getByTestId('export-report').click()
  await downloadPromise
  expect(requests[0].record_id).toBe(FULL_RECORD.id)
})
