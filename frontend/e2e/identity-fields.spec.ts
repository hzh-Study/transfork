import { expect, test } from '@playwright/test'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'

/**
 * 工单 04：身份资料管理旅程（真实后端）。
 * 覆盖 AC1/AC4/AC5 的用户可见面：手动创建/编辑/删除独立身份字段、
 * 默认过滤展示、逐字段按次放行后的预览文本与放行/过滤标记。
 * 不自动提取、应用级加密、清空与锁定由后端契约测试覆盖。
 */

test('身份资料手动 CRUD 与按次放行过滤预览旅程', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟身份资料接口，需要真实后端')
  // 约 8 段「跟随网络」断言；墙 = 8 × 45s（宿主最坏往返 25–35s，见 docs/e2e.md）
  test.setTimeout(8 * NETWORK_ASSERT_TIMEOUT)

  // 私库可能残留上一轮数据：先清空业务数据再进入空状态
  await page.goto('/identity')
  await page.evaluate(() => fetch('/api/clear-all', { method: 'DELETE' }))
  await page.reload()
  await expect(page.getByTestId('identity-empty')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  // —— 手动创建：姓名 ——
  await page.getByTestId('identity-create-button').click()
  const createDialog = page.getByRole('dialog', { name: '添加身份资料' })
  await expect(createDialog).toBeVisible()
  await createDialog.getByTestId('identity-value-input').fill('张三')
  await createDialog.getByTestId('identity-save-button').click()
  await expect(page.getByTestId('identity-status')).toContainText('已添加', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  const nameItem = page.getByTestId('identity-list').locator('article').filter({ hasText: '姓名' })
  await expect(nameItem).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  // —— 手动创建：电话（选择类别） ——
  await page.getByTestId('identity-create-button').click()
  await expect(createDialog).toBeVisible()
  // el-select 内层 input 被选中文本覆盖会拦截点击；点占位文本展开下拉（与 role-rules 用法一致）
  await createDialog.getByTestId('identity-kind-select').getByText('姓名').click()
  await page.getByRole('option', { name: '电话', exact: true }).click()
  await createDialog.getByTestId('identity-value-input').fill('13800000000')
  await createDialog.getByTestId('identity-save-button').click()
  await expect(page.getByTestId('identity-status')).toContainText('已添加', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  const phoneItem = page.getByTestId('identity-list').locator('article').filter({ hasText: '电话' })
  await expect(phoneItem).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  // —— 编辑电话内容 ——
  await phoneItem.getByTestId(/^identity-edit-button-/).click()
  const editDialog = page.getByRole('dialog', { name: '编辑身份资料' })
  await expect(editDialog).toBeVisible()
  await editDialog.getByTestId('identity-value-input').fill('13911112222')
  await editDialog.getByTestId('identity-save-button').click()
  await expect(page.getByTestId('identity-status')).toContainText('已更新', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(
    page.getByTestId('identity-list').locator('article').filter({ hasText: '13911112222' }),
  ).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  // —— 默认过滤：两个字段都不外发，预览文本全部掩码 ——
  const previewText = page.getByTestId('identity-preview-text')
  await expect(previewText).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(previewText).toContainText('[已过滤身份信息]', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(previewText).not.toContainText('张三')
  await expect(previewText).not.toContainText('13911112222')
  await expect(page.getByTestId('identity-list').locator('article').filter({ hasText: '姓名' }).getByTestId('identity-status-filtered')).toBeVisible()
  await expect(phoneItem.getByTestId('identity-status-filtered')).toBeVisible()

  // —— 按次放行电话：预览显示实际放行字段，姓名仍过滤 ——
  // el-checkbox 的原生 input 被 CSS 隐藏不可点；点外层 label（import-pdf spec 同款）
  await page
    .locator('[data-testid^="identity-allow-row-"]')
    .filter({ hasText: '电话' })
    .locator('.el-checkbox')
    .click()
  await expect(page.getByText('放行：电话')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByText('过滤：姓名')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(previewText).toContainText('13911112222', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(previewText).not.toContainText('张三')
  await expect(phoneItem.getByTestId('identity-status-released')).toBeVisible()

  // —— 删除姓名字段：列表与预览同步移除 ——
  await nameItem.getByTestId(/^identity-delete-button-/).click()
  const deleteDialog = page.getByRole('dialog', { name: '删除身份资料' })
  await expect(deleteDialog).toBeVisible()
  await deleteDialog.getByTestId('identity-confirm-delete').click()
  await expect(page.getByTestId('identity-status')).toContainText('已删除', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(nameItem).toHaveCount(0, { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByText('过滤：姓名')).toHaveCount(0, { timeout: NETWORK_ASSERT_TIMEOUT })
})
