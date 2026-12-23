import { expect, test } from '@playwright/test'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'

/**
 * 工单 10：自定义模板管理旅程（真实后端）。
 * 覆盖：创建模板 → 导入（疑似敏感内容提示确认 + 同名冲突差异与另存为）→
 * 导出预览（内容 + 外部文件提醒）→ 删除。导入是 multipart 文件上传，
 * mock-api 不模拟，需要真实后端。
 */
const MOCK_SKIP = 'mock-api 不模拟模板文件导入，需要真实后端'

test('模板创建、导入提示与同名处理、导出预览与删除旅程', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  // 旅程含约 9 段「跟随网络」断言；墙 = 9 × 45s（宿主最坏往返 25–35s，见 docs/e2e.md）
  test.setTimeout(9 * NETWORK_ASSERT_TIMEOUT)

  const stamp = Date.now()
  const templateName = `互联网简洁风-${stamp}`
  const importName = `社区模板-${stamp}`

  await page.goto('/settings/templates')
  await expect(page.getByTestId('templates-view')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  // —— 创建模板：默认已启用 ——
  await page.getByTestId('template-create-button').click()
  await page.getByTestId('template-name-input').fill(templateName)
  await page.getByTestId('template-rules-input').fill('保持要点简洁\n优先用动词开头')
  await page.getByTestId('template-keywords-input').fill('用户增长')
  await page.getByTestId('template-style-input').fill('专业、简洁，避免夸张措辞')
  await page.getByTestId('template-save-button').click()
  await expect(page.getByTestId('template-status')).toContainText('模板已保存', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  const createdCard = page
    .getByTestId('template-card')
    .filter({ has: page.getByRole('heading', { name: templateName, exact: true }) })
  await expect(createdCard).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(createdCard.getByTestId('template-enabled-badge')).toHaveText('已启用')

  // —— 导入 ①：疑似联系方式 → 提示确认；确认后导入成功且默认未启用 ——
  const sensitiveFile = {
    name: 'community-template.json',
    mimeType: 'application/json',
    buffer: Buffer.from(
      JSON.stringify({
        format: 'offresume-template',
        format_version: '1',
        definition: {
          name: importName,
          optimization_rules: ['回信到 hr@example.com 后再对齐措辞'],
          keyword_preferences: ['远程办公'],
          expression_style: '克制、清晰',
        },
      }),
      'utf-8',
    ),
  }
  await page.getByTestId('template-import-button').click()
  await page.getByTestId('template-import-file').setInputFiles(sensitiveFile)
  await expect(page.getByTestId('template-sensitive-dialog').or(page.getByText('疑似敏感内容'))).toBeVisible({
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(page.getByTestId('template-sensitive-list')).toContainText('联系方式', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await page.getByTestId('template-sensitive-confirm').click()
  await expect(page.getByTestId('template-status')).toContainText('默认未启用', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  const importedCard = page
    .getByTestId('template-card')
    .filter({ has: page.getByRole('heading', { name: importName, exact: true }) })
  await expect(importedCard).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(importedCard.getByTestId('template-enabled-badge')).toHaveText('未启用')

  // —— 导入 ②：同名冲突 → 展示差异 → 另存为 ——
  const sameNameFile = {
    name: 'same-name-template.json',
    mimeType: 'application/json',
    buffer: Buffer.from(
      JSON.stringify({
        format: 'offresume-template',
        format_version: '1',
        definition: {
          name: templateName,
          optimization_rules: ['只保留三条要点'],
          keyword_preferences: ['用户增长'],
          expression_style: '更口语',
        },
      }),
      'utf-8',
    ),
  }
  await page.getByTestId('template-import-button').click()
  await page.getByTestId('template-import-file').setInputFiles(sameNameFile)
  await expect(page.getByTestId('template-conflict-message')).toContainText('同名模板', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(page.getByTestId('template-conflict-diff')).toContainText('只保留三条要点', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(page.getByTestId('template-new-name-input')).toHaveValue(`${templateName}（导入）`)
  await page.getByTestId('template-save-as-button').click()
  await expect(page.getByTestId('template-status')).toContainText('默认未启用', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  const savedAsCard = page
    .getByTestId('template-card')
    .filter({ has: page.getByRole('heading', { name: `${templateName}（导入）`, exact: true }) })
  await expect(savedAsCard).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  // —— 导出预览：先看内容与外部文件提醒，确认后才导出 ——
  await createdCard.getByTestId('template-export-button').click()
  await expect(page.getByTestId('template-export-warning')).toContainText('外部文件', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(page.getByTestId('template-export-content')).toContainText(templateName, {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(page.getByTestId('template-export-content')).toContainText('保持要点简洁')
  await expect(page.getByTestId('template-export-content')).not.toContainText('enabled')
  await page.getByTestId('template-export-confirm').click()
  await expect(page.getByTestId('template-status')).toContainText('外部文件', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // —— 删除：确认后卡片消失 ——
  await createdCard.getByTestId('template-delete-button').click()
  await page.getByTestId('template-delete-confirm').click()
  await expect(page.getByTestId('template-status')).toContainText('已删除模板', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(
    page.getByTestId('template-card').filter({ has: page.getByRole('heading', { name: templateName, exact: true }) }),
  ).toHaveCount(0, {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
})
