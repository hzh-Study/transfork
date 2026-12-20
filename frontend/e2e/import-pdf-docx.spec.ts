import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

// V1 工单 05：PDF/.docx 导入用户旅程（真实 FastAPI/MySQL）。
// mock 模式不模拟文件解析，按约定显式 skip，不静默降低断言。

const here = path.dirname(fileURLToPath(import.meta.url))
const DOCX_FIXTURE = path.resolve(here, '../../backend/tests/fixtures/resume_text.docx')
const DOC_FIXTURE = path.resolve(here, '../../backend/tests/fixtures/resume_old.doc')

const MOCK_SKIP = 'mock-api 不模拟 PDF/Word 文件解析，需要真实后端'

async function versionCount(page: import('@playwright/test').Page): Promise<number> {
  const response = await page.request.get('/api/resume-versions')
  const body = (await response.json()) as { versions: unknown[] }
  return body.versions.length
}

test('导入 .docx 夹具创建新版本并显示结构化内容', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  await page.goto('/')
  const before = await versionCount(page)

  await page.getByTestId('open-import-pdf-docx').click()
  await page.getByTestId('import-file-input').setInputFiles(DOCX_FIXTURE)
  const dialog = page.getByTestId('import-dialog')
  await expect(dialog).toBeVisible()
  // 默认版本名取文件名（去扩展名），可修改
  await expect(page.getByTestId('import-version-name')).toHaveValue('resume_text')
  await page.getByTestId('import-version-name').fill('导入的简历版本')
  await page.getByTestId('import-confirm').click()

  // 仅成功后创建新版本并自动选中：对话框关闭、原文与结构化内容可见
  await expect(dialog).toBeHidden()
  await expect(page.getByLabel('原始简历文本')).toHaveValue(/星河科技/)
  await expect(page.getByRole('heading', { name: '工作经历' })).toBeVisible()
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue(/星河科技 \| 工程师/)
  expect(await versionCount(page)).toBe(before + 1)
})

test('导入 .doc 被拒绝并说明原因，不创建版本', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  await page.goto('/')
  const before = await versionCount(page)

  await page.getByTestId('open-import-pdf-docx').click()
  await page.getByTestId('import-file-input').setInputFiles(DOC_FIXTURE)
  await page.getByTestId('import-confirm').click()

  await expect(page.getByTestId('import-error')).toContainText('.doc')
  await expect(page.getByTestId('import-dialog')).toBeVisible()
  expect(await versionCount(page)).toBe(before)
})

test('保留源文件后可查看、下载并单独删除', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  await page.goto('/')

  await page.getByTestId('open-import-pdf-docx').click()
  await page.getByTestId('import-file-input').setInputFiles(DOCX_FIXTURE)
  // el-checkbox 的 data-testid 落在外层 label 上，点击切换并断言已选中
  await page.getByTestId('import-keep-source').click()
  await expect(page.getByTestId('import-keep-source')).toHaveClass(/is-checked/)
  await page.getByTestId('import-confirm').click()
  await expect(page.getByTestId('import-dialog')).toBeHidden()

  // 成功保留后：版本中展示文件信息，可下载（HTTP 200 + 附件头）并单独删除
  const info = page.getByTestId('source-file-info')
  await expect(info).toContainText('resume_text.docx')
  const versionId = await (async () => {
    const response = await page.request.get('/api/resume-versions')
    const body = (await response.json()) as { selected_id: number }
    return body.selected_id
  })()
  const content = await page.request.get(`/api/resume-versions/${versionId}/source-file/content`)
  expect(content.status()).toBe(200)
  expect(content.headers()['content-disposition']).toContain('resume_text.docx')

  await page.getByTestId('source-file-delete').click()
  await expect(info).toBeHidden()
  const after = await page.request.get(`/api/resume-versions/${versionId}/source-file`)
  expect(after.status()).toBe(404)
  // 单独删除不影响版本本身
  expect(await versionCount(page)).toBeGreaterThanOrEqual(1)
})
