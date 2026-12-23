import path from 'node:path'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

// V1 工单 12：ATS 版式检测的用户旅程（真实 FastAPI/MySQL；纯本地检测，无需模型服务）。
// mock-api 不模拟 ATS 检测语义，按约定显式 skip，不静默降低断言。
// 断言覆盖：来源选择（保留源文件 vs 本次临时文件 + 隐私提示）、版式发现展示、
// 纯版式整改只给修正说明（无结构化写回）、文本整改沿用工单 11 流程、
// 记录列表/单条删除/源文件删除后标记基于旧内容、单条记录 PDF 下载。

const MOCK_SKIP = 'mock-api 不模拟 ATS 版式检测旅程，需要真实后端'

const here = path.dirname(fileURLToPath(import.meta.url))
const LAYOUT_IMAGE_PDF = path.resolve(here, '../../backend/tests/fixtures/layout_image.pdf')
const LAYOUT_TABLE_DOCX = path.resolve(here, '../../backend/tests/fixtures/layout_table.docx')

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

/** 清空全部数据并建立带文本问题的版本（无保留源文件）。 */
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

/** 通过导入对话框创建带保留源文件的版本。 */
async function importWithSource(page: Page, fixturePath: string, versionName: string) {
  await page.goto('/')
  await page.getByTestId('open-import-pdf-docx').click()
  await page.getByTestId('import-file-input').setInputFiles(fixturePath)
  await page.getByTestId('import-keep-source').click()
  await expect(page.getByTestId('import-keep-source')).toHaveClass(/is-checked/)
  await page.getByTestId('import-version-name').fill(versionName)
  await page.getByTestId('import-confirm').click()
  await expect(page.getByTestId('import-dialog')).toBeHidden()
}

async function runDetection(page: Page) {
  await page.goto('/ats')
  await page.getByTestId('start-ats-check').click()
  await expect(page.getByTestId('ats-status')).toContainText('检测完成', { timeout: NETWORK_ASSERT_TIMEOUT })
}

async function historyCount(page: Page): Promise<number> {
  return page.evaluate(async () => {
    const resp = await fetch('/api/resume/current/history')
    if (!resp.ok) throw new Error(`history HTTP ${resp.status}`)
    return ((await resp.json()) as { history: unknown[] }).history.length
  })
}

test('临时文件来源：选择、隐私提示、版式发现与内容核对提示', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, 'ATS 版式临时文件旅程', RAW_MESSY)

  // 无保留源文件：默认回退纯文本并明确说明
  await page.goto('/ats')
  await expect(page.getByTestId('ats-source-label')).toContainText('当前结构化简历 + 未识别内容')
  await expect(page.getByTestId('ats-no-retained-source')).toBeVisible()

  // 切到本次临时文件：显示文件选择与「仅本次读取、不保存」隐私说明
  await page.getByTestId('ats-source-temp').click()
  await expect(page.getByTestId('ats-temp-privacy-note')).toContainText('仅本次读取、不保存')
  await page.getByTestId('ats-temp-file-input').setInputFiles(LAYOUT_IMAGE_PDF)
  await expect(page.getByTestId('ats-temp-file-name')).toContainText('layout_image.pdf')
  await expect(page.getByTestId('ats-source-label')).toContainText('仅本次读取、不保存')

  await page.getByTestId('start-ats-check').click()
  await expect(page.getByTestId('ats-status')).toContainText('检测完成', { timeout: NETWORK_ASSERT_TIMEOUT })

  // 记录显示本次实际来源：临时文件 + 文件名 + 隐私说明
  await expect(page.getByTestId('ats-record-source')).toContainText('本次临时文件：layout_image.pdf')
  await expect(page.getByTestId('ats-record-source')).toContainText('仅本次读取、不保存')

  // 版式发现：图片项可检测（有风险 + 依据），不再是「无法检测」
  const images = page.getByTestId('ats-item-special_elements-images')
  await expect(images).toContainText('发现图片 1 处')
  await expect(images).not.toContainText('无法检测')

  // 英文文件 vs 中文版本 → 内容可能不一致的核对提示（非阻断，检测已完成）
  await expect(page.getByTestId('ats-mismatch-hint')).toContainText('不一致')

  // 纯版式问题只给修正说明：版式项带修正说明，文本整改区声明不提供结构化写回
  await expect(page.getByTestId('ats-item-font_layout-single_column')).toContainText('修正说明')
  await expect(page.getByRole('heading', { name: '文本整改建议' })).toBeVisible()
})

test('保留源文件默认来源：导入保留后默认检测并显示来源名称', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await importWithSource(page, LAYOUT_TABLE_DOCX, 'ATS 版式保留源旅程')

  await page.goto('/ats')
  // 默认来源 = 保留源文件，且显示文件名
  await expect(page.getByTestId('ats-source-label')).toContainText('保留源文件：layout_table.docx')
  await expect(page.getByTestId('ats-retained-filename')).toContainText('layout_table.docx')

  await page.getByTestId('start-ats-check').click()
  await expect(page.getByTestId('ats-status')).toContainText('检测完成', { timeout: NETWORK_ASSERT_TIMEOUT })

  // 记录显示来源类型与名称
  await expect(page.getByTestId('ats-record-source')).toContainText('保留源文件：layout_table.docx')
  await expect(page.getByTestId('ats-record-source-label')).toContainText('保留源文件：layout_table.docx')

  // 版式发现：表格可检测且有风险 + 依据
  const tables = page.getByTestId('ats-item-special_elements-tables')
  await expect(tables).toContainText('发现表格 1 个')
  await expect(tables).toContainText('ATS 难以解析表格内容')

  // 显式切纯文本：来源回到纯文本且版式项无法检测
  await page.getByTestId('ats-source-text').click()
  await page.getByTestId('start-ats-check').click()
  await expect(page.getByTestId('ats-status')).toContainText('检测完成', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('ats-record-source')).toContainText('当前结构化简历 + 未识别内容')
  await expect(page.getByTestId('ats-item-special_elements-images')).toContainText('无法检测')
})

test('版式整改只给修正说明；文本整改仍可逐条确认写入', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, 'ATS 版式整改旅程', RAW_MESSY)
  await page.goto('/ats')
  await page.getByTestId('ats-source-temp').click()
  await page.getByTestId('ats-temp-file-input').setInputFiles(LAYOUT_IMAGE_PDF)
  await page.getByTestId('start-ats-check').click()
  await expect(page.getByTestId('ats-status')).toContainText('检测完成', { timeout: NETWORK_ASSERT_TIMEOUT })

  // 纯版式问题：检测项有 0 分 + 修正说明，但没有接受/拒绝/编辑按钮
  const images = page.getByTestId('ats-item-special_elements-images')
  await expect(images).toContainText('0 分')
  await expect(images).toContainText('修正说明')
  await expect(images.getByRole('button')).toHaveCount(0)
  const remediationSection = page.getByRole('list', { name: '文本整改建议列表' })
  await expect(remediationSection).toBeVisible()
  // 版式项不进入结构化整改建议列表（只给定位与修正说明）
  await expect(remediationSection).not.toContainText('图片不影响解析')
  await expect(remediationSection).not.toContainText('表格可被线性解析')

  // 文本整改继续复用工单 11 的确认流程：接受联系方式建议 → 一条修改历史
  const before = await historyCount(page)
  const contactItem = page.getByTestId('ats-remediation-rm-personal_info-entry-0')
  await expect(contactItem).toContainText('待处理')
  await contactItem.getByRole('button', { name: '接受' }).click()
  await expect(page.getByTestId('ats-status')).toContainText('生成一条修改历史')
  expect(await historyCount(page)).toBe(before + 1)
})

test('记录列表、单条删除与源文件删除后的旧内容标记', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await importWithSource(page, LAYOUT_TABLE_DOCX, 'ATS 版式记录旅程')
  await runDetection(page)
  await runDetection(page)

  // 记录列表：多条、时间倒序、显示来源类型与名称（规范标签为「类型：文件名」）
  const items = page.getByTestId('ats-record-item')
  await expect(items).toHaveCount(2)
  await expect(items.first()).toContainText('保留源文件：layout_table.docx')
  await expect(page.getByTestId('ats-record-stale')).toHaveCount(0)

  // 单条删除：确认后不可恢复，其余保留
  await items.nth(0).getByRole('button', { name: '删除' }).click()
  const deleteDialog = page.getByTestId('ats-delete-dialog')
  await expect(deleteDialog).toBeVisible()
  await page.getByTestId('ats-delete-confirm').click()
  await expect(page.getByTestId('ats-status')).toContainText('无法恢复')
  await expect(items).toHaveCount(1)

  // 源文件删除 → 既有记录保留但标记基于旧内容（源文件已变化）
  const versionId = await (async () => {
    const response = await page.request.get('/api/resume-versions')
    const body = (await response.json()) as { selected_id: number }
    return body.selected_id
  })()
  const removed = await page.request.delete(`/api/resume-versions/${versionId}/source-file`)
  expect(removed.status()).toBe(200)

  await page.reload()
  await expect(page.getByTestId('ats-record-stale')).toBeVisible()
  await expect(page.getByTestId('ats-record-stale')).toContainText('基于旧内容（源文件已变化）')

  // 源文件已删除 → 下一次默认检测回退纯文本
  await page.getByTestId('start-ats-check').click()
  await expect(page.getByTestId('ats-status')).toContainText('检测完成', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('ats-record-source')).toContainText('当前结构化简历 + 未识别内容')
})

test('版式来源的 ATS 记录可单独下载 PDF', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await importWithSource(page, LAYOUT_TABLE_DOCX, 'ATS 版式导出旅程')
  await runDetection(page)

  const downloadPromise = page.waitForEvent('download')
  await page.getByTestId('ats-record-item').first().getByRole('button', { name: '导出 PDF' }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe('offresume-ats-check.pdf')
  const downloadPath = await download.path()
  const bytes = await readFile(downloadPath)
  expect(bytes.subarray(0, 4).toString('latin1')).toBe('%PDF')
})
