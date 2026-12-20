import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'

// V1 工单 11：ATS 文本检测的用户旅程（真实 FastAPI/MySQL；纯本地检测，无需模型服务）。
// mock-api 不模拟 ATS 检测与整改语义，按约定显式 skip，不静默降低断言。
// 断言覆盖：检测来源显示、四维评分与部分覆盖（版式维度无法检测）、
// 文本整改逐条确认写入 + 一条修改历史、记录时间倒序留存与单条确认删除、
// 单条记录 PDF 下载、内容变化后旧记录标记基于旧内容。

const MOCK_SKIP = 'mock-api 不模拟 ATS 检测旅程，需要真实后端'

const RAW_MESSY = [
  '## 个人信息',
  '',
  '联系电话：138-0000-0000',
  '',
  '## 教育经历',
  '',
  '星河大学｜2018年9月-2022年6月',
  '',
  '## 工作经历',
  '',
  '星河科技｜资深工程师',
  '- 于2020/3-2021/5带队🚀',
  '',
  '## 技能清单',
  '',
  'Python、**FastAPI**',
].join('\n')

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** 清空全部数据并建立带文本问题的版本（产生一次检测所需的结构化简历）。 */
async function resetToVersion(page: Page, name: string, rawText: string) {
  await page.goto('/')
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await page.evaluate(
        async ({ name, rawText }) => {
          const controller = new AbortController()
          const timer = setTimeout(() => controller.abort(), 10000)
          try {
            const clear = await fetch('/api/clear-all', { method: 'DELETE', signal: controller.signal })
            if (!clear.ok) throw new Error(`clear-all HTTP ${clear.status}`)
            const put = await fetch('/api/resume/current', {
              method: 'PUT',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ raw_text: rawText, version_name: name }),
              signal: controller.signal,
            })
            if (!put.ok) throw new Error(`PUT /resume/current HTTP ${put.status}`)
          } finally {
            clearTimeout(timer)
          }
        },
        { name, rawText },
      )
      await page.reload()
      return
    } catch {
      if (attempt === 2) throw new Error('初始化测试简历版本失败（多次重试后仍不可用）')
      await sleep(400)
    }
  }
}

async function historyCount(page: Page): Promise<number> {
  return page.evaluate(async () => {
    const resp = await fetch('/api/resume/current/history')
    if (!resp.ok) throw new Error(`history HTTP ${resp.status}`)
    return ((await resp.json()) as { history: unknown[] }).history.length
  })
}

async function currentResume(page: Page) {
  return page.evaluate(async () => {
    const resp = await fetch('/api/resume/current')
    if (!resp.ok) throw new Error(`resume HTTP ${resp.status}`)
    return (await resp.json()) as {
      resume: {
        structureRevision: number
        sections: Array<{ type: string; entries: string[] }>
      } | null
    }
  })
}

function sectionEntries(resume: NonNullable<Awaited<ReturnType<typeof currentResume>>['resume']>, type: string) {
  return resume.sections.find((s) => s.type === type)?.entries ?? []
}

async function runDetection(page: Page) {
  await page.goto('/ats')
  await page.getByTestId('start-ats-check').click()
  await expect(page.getByTestId('ats-status')).toContainText('检测完成', { timeout: 15000 })
}

test('检测旅程：来源显示、四维评分、部分覆盖与版式维度无法检测', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, 'ATS 检测旅程', RAW_MESSY)
  await runDetection(page)

  // 来源逐次显式显示：纯文本来源，原始简历文本不是检测来源
  await expect(page.getByTestId('ats-source-label')).toContainText('当前结构化简历 + 未识别内容')
  await expect(page.getByTestId('ats-record-source')).toContainText('当前结构化简历 + 未识别内容')

  // 四维评分与总分：只对可检测维度取算术平均，不设通过线或等级
  await expect(page.getByTestId('ats-composite')).toContainText('总分：33.3')
  await expect(page.getByText('不设通过线或等级')).toBeVisible()
  await expect(page.getByTestId('ats-coverage')).toContainText('可检测维度 3/4')
  await expect(page.getByTestId('ats-coverage')).toContainText('可检测项 6/12')

  await expect(page.getByTestId('ats-dimension-format_standards')).toContainText('格式规范')
  await expect(page.getByTestId('ats-dimension-section_headings')).toContainText('章节标题')
  await expect(page.getByTestId('ats-dimension-font_layout')).toContainText('字体与布局')
  await expect(page.getByTestId('ats-dimension-special_elements')).toContainText('特殊元素')

  // 部分覆盖：字体与布局整体无法检测（不计零分、不视为通过），并给出修正说明
  const fontLayout = page.getByTestId('ats-dimension-font_layout')
  await expect(fontLayout).toContainText('无法检测')
  await expect(page.getByTestId('ats-item-font_layout-font_family')).toContainText('无法检测')
  await expect(page.getByTestId('ats-item-font_layout-font_family')).toContainText('修正说明')
  await expect(page.getByTestId('ats-item-special_elements-images')).toContainText('无法检测')

  // 逐项依据可见
  await expect(page.getByTestId('ats-item-format_standards-time_format')).toContainText('2018年9月')
  await expect(page.getByTestId('ats-item-section_headings-standard_titles')).toContainText('全部章节使用标准命名')
})

test('文本整改确认：逐条接受写入当前版本并生成一条修改历史', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, 'ATS 整改旅程', RAW_MESSY)
  await runDetection(page)

  const before = await historyCount(page)

  // 接受联系方式整改
  const contactItem = page.getByTestId('ats-remediation-rm-personal_info-entry-0')
  await expect(contactItem).toContainText('待处理')
  await contactItem.getByRole('button', { name: '接受' }).click()
  await expect(page.getByTestId('ats-status')).toContainText('生成一条修改历史')
  await expect(contactItem).toContainText('已接受')

  // 编辑时间格式整改并写入
  const educationItem = page.getByTestId('ats-remediation-rm-education-entry-0')
  await educationItem.getByRole('button', { name: '编辑' }).click()
  await educationItem
    .getByTestId('ats-remediation-rm-education-entry-0-edit-text')
    .fill('星河大学｜2018.09-2022.06（已核对）')
  await educationItem.getByRole('button', { name: '确认写入' }).click()
  await expect(page.getByTestId('ats-status')).toContainText('生成一条修改历史')

  // 拒绝只翻状态，不改简历
  const skillsItem = page.getByTestId('ats-remediation-rm-skills-entry-0')
  const resumeBeforeReject = await currentResume(page)
  await skillsItem.getByRole('button', { name: '拒绝' }).click()
  await expect(page.getByTestId('ats-status')).toContainText('未修改简历')
  const resumeAfterReject = await currentResume(page)
  expect(resumeAfterReject.resume!.structureRevision).toBe(resumeBeforeReject.resume!.structureRevision)

  const after = await historyCount(page)
  expect(after).toBe(before + 2) // 两次写入 = 两条修改历史（拒绝不产生历史）
  const resume = await currentResume(page)
  expect(sectionEntries(resume.resume!, 'personal_info')[0]).toBe('联系电话：13800000000')
  expect(sectionEntries(resume.resume!, 'education')[0]).toBe('星河大学｜2018.09-2022.06（已核对）')
  expect(sectionEntries(resume.resume!, 'skills')[0]).toContain('Python、**FastAPI**')
})

test('记录留存与单条删除：多条按时间倒序、确认删除不可恢复', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, 'ATS 记录旅程', RAW_MESSY)
  await runDetection(page)
  await runDetection(page)

  const items = page.getByTestId('ats-record-item')
  await expect(items).toHaveCount(2)
  // 时间倒序：最新一次检测在最前
  const firstStamp = await items.nth(0).locator('p').first().innerText()
  const secondStamp = await items.nth(1).locator('p').first().innerText()
  expect(firstStamp >= secondStamp).toBe(true)

  // 单条删除需确认：先弹确认框，取消不删，确认后不可恢复
  await items.nth(0).getByRole('button', { name: '删除' }).click()
  const deleteDialog = page.getByTestId('ats-delete-dialog')
  await expect(deleteDialog).toBeVisible()
  await expect(deleteDialog).toContainText('无法恢复')
  await deleteDialog.getByRole('button', { name: '取消' }).click()
  await expect(items).toHaveCount(2)

  await items.nth(0).getByRole('button', { name: '删除' }).click()
  await page.getByTestId('ats-delete-confirm').click()
  await expect(page.getByTestId('ats-status')).toContainText('无法恢复')
  await expect(items).toHaveCount(1)
})

test('单条 ATS 记录可单独下载 PDF', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, 'ATS 导出旅程', RAW_MESSY)
  await runDetection(page)

  const downloadPromise = page.waitForEvent('download')
  await page.getByTestId('ats-record-item').first().getByRole('button', { name: '导出 PDF' }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe('offresume-ats-check.pdf')
  const path = await download.path()
  const bytes = await readFile(path)
  expect(bytes.subarray(0, 4).toString('latin1')).toBe('%PDF')
})

test('简历内容变化后旧记录保留但标记基于旧内容', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, 'ATS 旧内容旅程', RAW_MESSY)
  await runDetection(page)
  await expect(page.getByTestId('ats-record-stale')).toHaveCount(0)

  // 结构化编辑（内容变化）
  await page.evaluate(async () => {
    const resp = await fetch('/api/resume/current')
    const { resume } = (await resp.json()) as {
      resume: { rawRevision: number; structureRevision: number; sections: Array<{ type: string; entries: string[] }> }
    }
    const sections = resume.sections.map((section) =>
      section.type === 'skills' ? { ...section, entries: ['Python、FastAPI、MySQL'] } : section,
    )
    const put = await fetch('/api/resume/current/structured', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sections,
        raw_revision: resume.rawRevision,
        structure_revision: resume.structureRevision,
      }),
    })
    if (!put.ok) throw new Error(`structured HTTP ${put.status}`)
  })

  await page.reload()
  await expect(page.getByTestId('ats-record-stale')).toBeVisible()
  await expect(page.getByTestId('ats-record-stale')).toContainText('基于旧内容')
  // 结果详情同样标记，且评分快照仍可查看
  await expect(page.getByTestId('ats-result-stale')).toContainText('基于旧内容')
  await expect(page.getByTestId('ats-composite')).toContainText('33.3')
})
