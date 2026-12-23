import { expect, test } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT } from './helpers'

// V2 工单 03：职业档案用户旅程（真实后端）。
// mock-api 不模拟职业档案端点，按约定显式 skip，不静默降低断言。

const MOCK_SKIP = 'mock-api 不模拟职业档案旅程，需要真实后端'

test.describe('职业档案管理', () => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  test.setTimeout(FILE_WALL_TIMEOUT)

  test('列表、创建、编辑、状态流转、搜索筛选、删除影响与历史恢复', async ({ page, request }) => {
    // 全套串行前置自持：前面的 spec（工单 05/06）会留下档案条目，
    // 本旅程从空列表开始——逐条删除而不是 clear-all，避免波及简历等其他数据。
    const listed = await request.get('/api/career-profile/entries')
    expect(listed.ok()).toBeTruthy()
    const { entries } = (await listed.json()) as { entries: Array<{ id: number }> }
    for (const entry of entries) {
      const removed = await request.delete(`/api/career-profile/entries/${entry.id}`)
      expect(removed.ok()).toBeTruthy()
    }

    await page.goto('/')
    await page.getByRole('link', { name: '职业档案' }).click()
    await expect(page.getByRole('heading', { name: '职业档案' })).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(page.getByTestId('career-empty')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

    // 创建第一条条目（默认草稿）
    await page.getByTestId('career-create-button').click()
    const dialog = page.getByTestId('career-form-dialog')
    await expect(dialog).toBeVisible()
    await page.getByTestId('career-form-type').selectOption('work_experience')
    await page.getByTestId('career-form-title').fill('高级工程师')
    await page.getByTestId('career-form-body').fill('负责服务端开发与架构设计')
    await page.getByTestId('career-form-org').fill('星河科技')
    await page.getByTestId('career-form-tags').fill('后端、架构')
    await page.getByTestId('career-form-time-start').fill('2021-03')
    await page.getByTestId('career-form-time-end').fill('2024-06')
    await page.getByTestId('career-form-evidence').fill('晋升邮件与绩效面谈记录')
    await page.getByTestId('career-form-submit').click()
    await expect(dialog).toBeHidden({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('career-count')).toContainText('共 1 条', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    // 第一条的 id 从列表项推导
    const firstTitle = page.locator('[data-testid^="career-entry-title-"]').first()
    await expect(firstTitle).toHaveText('高级工程师')
    const firstId = (await firstTitle.getAttribute('data-testid'))!.replace('career-entry-title-', '')

    // 创建第二条（教育培训），并直接标为已核实
    await page.getByTestId('career-create-button').click()
    await page.getByTestId('career-form-type').selectOption('education')
    await page.getByTestId('career-form-title').fill('计算机科学学士')
    await page.getByTestId('career-form-org').fill('星河大学')
    await page.getByTestId('career-form-time-start').fill('2015-09')
    await page.getByTestId('career-form-time-end').fill('2019-06')
    await page.getByTestId('career-form-submit').click()
    await expect(dialog).toBeHidden({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('career-count')).toContainText('共 2 条', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    const eduTitle = page.locator('[data-testid^="career-entry-title-"]', { hasText: '计算机科学学士' }).first()
    const eduId = (await eduTitle.getAttribute('data-testid'))!.replace('career-entry-title-', '')
    await page.getByTestId(`career-entry-verify-${eduId}`).click()
    await expect(page.getByTestId(`career-entry-status-${eduId}`)).toHaveText('已核实', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(page.getByTestId(`career-entry-selectable-${eduId}`)).toBeVisible()

    // 编辑已核实条目 → 自动回到待确认
    await page.getByTestId(`career-entry-edit-${eduId}`).click()
    await page.getByTestId('career-form-title').fill('计算机科学学士（修订）')
    await page.getByTestId('career-form-submit').click()
    await expect(dialog).toBeHidden({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId(`career-entry-status-${eduId}`)).toHaveText('待确认', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(page.getByTestId(`career-entry-title-${eduId}`)).toHaveText('计算机科学学士（修订）')

    // 搜索：只命中工作经历条目
    await page.getByTestId('career-search-input').fill('架构设计')
    await page.getByTestId('career-filter-apply').click()
    await expect(page.getByTestId('career-count')).toContainText('共 1 条', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(page.getByTestId(`career-entry-title-${firstId}`)).toBeVisible()

    // 类型筛选：教育培训
    await page.getByTestId('career-search-input').fill('')
    await page.getByTestId('career-filter-type').selectOption('education')
    await page.getByTestId('career-filter-apply').click()
    await expect(page.getByTestId('career-count')).toContainText('共 1 条', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(page.getByTestId(`career-entry-title-${eduId}`)).toBeVisible()

    // 仅已核实筛选：两条都还不是已核实（edu 被编辑回待确认）→ 0 条
    await page.getByTestId('career-filter-type').selectOption('')
    await page.getByTestId('career-filter-selectable').check()
    await page.getByTestId('career-filter-apply').click()
    await expect(page.getByTestId('career-count')).toContainText('共 0 条', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await page.getByTestId('career-filter-selectable').uncheck()
    await page.getByTestId('career-filter-apply').click()
    await expect(page.getByTestId('career-count')).toContainText('共 2 条', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    // 历史：编辑后有多条记录，恢复到创建状态
    await page.getByTestId(`career-entry-history-${eduId}`).click()
    const historyDialog = page.getByTestId('career-history-dialog')
    await expect(historyDialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    const historyItems = historyDialog.locator('[data-testid^="career-history-item-"]')
    await expect(historyItems.first()).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    const historyCount = await historyItems.count()
    expect(historyCount).toBeGreaterThanOrEqual(3) // 创建 + 状态变更 + 编辑
    // 恢复到最早（创建）状态：标题回到「计算机科学学士」
    await historyDialog.locator('[data-testid^="career-history-restore-"]').last().click()
    await expect(page.getByTestId('career-status-message')).toContainText('已恢复', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await page.getByTestId('career-history-close').click()
    await expect(page.getByTestId(`career-entry-title-${eduId}`)).toHaveText('计算机科学学士', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    // 删除影响预览 + 确认删除
    await page.getByTestId(`career-entry-delete-${firstId}`).click()
    const deleteDialog = page.getByTestId('career-delete-dialog')
    await expect(deleteDialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('career-delete-no-references')).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await page.getByTestId('career-delete-confirm').click()
    await expect(deleteDialog).toBeHidden({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('career-count')).toContainText('共 1 条', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    // 批量删除剩余条目：预览 → 确认
    await page.getByTestId('career-select-all').click()
    await page.getByTestId('career-batch-button').click()
    await page.getByTestId('career-batch-action').selectOption('delete')
    await page.getByTestId('career-batch-run').click()
    await expect(page.getByTestId('career-batch-preview')).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await page.getByTestId('career-batch-confirm-delete').click()
    await expect(page.getByTestId('career-empty')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  })
})
