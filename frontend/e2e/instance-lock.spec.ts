import { expect, test } from '@playwright/test'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'

/**
 * 工单 01：实例访问密码与锁定生命周期（真实后端）。
 * 覆盖 AC1/AC2/AC5/AC6 的用户可见面：首次设置并确认密码、手动锁定后
 * 锁定状态与解锁入口可见、错误密码展示错误状态、销毁并重置的破坏性确认。
 * 闲置锁定与错误密码限制由后端契约测试覆盖（需要注入时钟/计数，不适合浏览器）。
 */
const MOCK_SKIP = 'mock-api 不模拟实例密码与锁定，需要真实后端'

test('实例密码初始化、锁定解锁与销毁并重置旅程', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  // 单测串行约 7 段「跟随网络」断言；墙 = 7 × 45s（宿主最坏往返 25–35s，见 docs/e2e.md）
  test.setTimeout(7 * NETWORK_ASSERT_TIMEOUT)

  // 全套串行前置自持：前面的 spec（如备份恢复）可能已设置实例密码。
  // 本旅程从「未设置密码」开始——已初始化则经公开 destroy 端点重置
  // （无需旧密码，与「忘记密码销毁并重置」同一路径）。
  const status = await (await request.get('/api/instance/status')).json() as { initialized: boolean }
  if (status.initialized) {
    const destroyed = await request.post('/api/instance/destroy', {
      data: { confirmation: '销毁并重置' },
    })
    expect(destroyed.ok()).toBeTruthy()
  }

  const password = `实例密码-${Date.now()}-a`

  // —— 首次初始化：设置并确认实例密码 ——
  await page.goto('/settings/instance')
  await expect(page.getByTestId('instance-settings-view')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('instance-status-badge')).toHaveText('未设置密码', { timeout: NETWORK_ASSERT_TIMEOUT })

  await page.getByTestId('setup-password-input').fill(password)
  await page.getByTestId('setup-confirm-input').fill(password)
  await page.getByTestId('setup-password-button').click()
  await expect(page.getByTestId('instance-status-badge')).toHaveText('已解锁', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('instance-settings-status')).toContainText('实例密码已设置', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // —— 手动锁定：锁定状态与重新解锁入口清楚可见 ——
  await page.getByTestId('lock-now-button').click()
  const overlay = page.getByTestId('instance-lock-overlay')
  await expect(overlay).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('instance-lock-title')).toHaveText('实例已锁定')

  // —— 错误密码：展示错误状态，不销毁也不改写数据 ——
  await page.getByTestId('unlock-password-input').fill('错误的密码-xyz')
  await page.getByTestId('unlock-button').click()
  await expect(page.getByTestId('unlock-error')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('unlock-error')).toContainText('密码错误')
  await expect(overlay).toBeVisible()

  // —— 正确密码解锁：遮罩消失，回到已解锁状态 ——
  await page.getByTestId('unlock-password-input').fill(password)
  await page.getByTestId('unlock-button').click()
  await expect(overlay).toBeHidden({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('instance-status-badge')).toHaveText('已解锁', { timeout: NETWORK_ASSERT_TIMEOUT })

  // —— 销毁并重置：必须逐字破坏性确认，确认后回到未初始化 ——
  await page.getByRole('button', { name: '忘记密码？销毁并重置…' }).click()
  await expect(page.getByTestId('destroy-confirm-button')).toBeDisabled()
  await page.getByTestId('destroy-confirmation-input').fill('清空')
  await expect(page.getByTestId('destroy-confirm-button')).toBeDisabled()
  await page.getByTestId('destroy-confirmation-input').fill('销毁并重置')
  await expect(page.getByTestId('destroy-confirm-button')).toBeEnabled()
  await page.getByTestId('destroy-confirm-button').click()
  await expect(page.getByTestId('instance-status-badge')).toHaveText('未设置密码', { timeout: NETWORK_ASSERT_TIMEOUT })
})
