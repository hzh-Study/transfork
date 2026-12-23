import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'

/**
 * 工单 12：加密全量备份与原子恢复（真实后端）。
 *
 * 旅程：备份清单 + 口令创建 → 文件真实落盘 → 恢复预览 → 恢复往返 →
 * 会话失效后重新解锁 → 数据回到备份时点。
 * 恢复会替换全部数据，必须用私有 e2e 库跑（E2E_DATABASE_URL=offresume_v2_12_e2e）。
 * mock-api 不模拟备份端点，跳过。
 */
const MOCK_SKIP = 'mock-api 不模拟备份与恢复端点，需要真实后端'
const INSTANCE_PASSWORD = `备份旅程密码-${Date.now()}-x`

test('备份创建、文件落盘、恢复往返与重新解锁旅程', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  // 8 段「跟随网络」断言；墙 = 8 × 45s（宿主最坏往返 25–35s，见 docs/e2e.md）
  test.setTimeout(8 * NETWORK_ASSERT_TIMEOUT)

  // —— 私有库自持：先销毁重建已知状态，再设置实例密码并造一份备份时点数据 ——
  await page.goto('/settings/backup')
  await page.evaluate(async ([password]) => {
    await fetch('/api/instance/destroy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmation: '销毁并重置' }),
    })
    await fetch('/api/instance/password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password, confirmation: password }),
    })
    await fetch('/api/resume-versions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '备份时点版本' }),
    })
  }, [INSTANCE_PASSWORD])

  const backupFile = path.join(
    os.tmpdir(),
    `offresume-e2e-backup-${Date.now()}.json`,
  )
  const passphrase = `备份口令-${Date.now()}-strong`

  try {
    // —— 备份清单可见（AC1） ——
    await expect(page.getByTestId('backup-restore-view')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('inventory-list')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('inventory-list')).toContainText('resume_versions', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    // —— 创建备份（AC2/AC3）：路径 + 两次口令 ——
    await page.getByTestId('create-path').fill(backupFile)
    await page.getByTestId('create-passphrase').fill(passphrase)
    await page.getByTestId('create-confirm').fill(passphrase)
    await page.getByTestId('create-submit').click()
    await expect(page.getByTestId('backup-status')).toContainText('备份已创建', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    // —— 文件真实落盘（AC2：用户选择的路径） ——
    expect(fs.existsSync(backupFile)).toBe(true)
    const raw = fs.readFileSync(backupFile, 'utf-8')
    expect(raw).toContain('offresume-backup')
    expect(raw).not.toContain(passphrase)

    // —— 备份之后新增数据：恢复后它必须消失（往返语义） ——
    await page.evaluate(async () => {
      await fetch('/api/resume-versions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: '备份后新增-不应残留' }),
      })
    })

    // —— 恢复预览：验证口令并展示替换范围（AC5/AC6） ——
    await page.getByTestId('restore-path').fill(backupFile)
    await page.getByTestId('restore-passphrase').fill(passphrase)
    await page.getByTestId('preview-submit').click()
    await expect(page.getByTestId('restore-preview')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('restore-preview')).toContainText('将被替换的当前数据')

    // —— 确认恢复（AC7/AC12）：数据回到备份时点，会话失效 ——
    await page.getByTestId('restore-submit').click()
    await expect(page.getByTestId('restore-result')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('restore-result')).toContainText('恢复完成')

    // —— 会话失效：锁定遮罩出现，用实例密码重新解锁（AC12） ——
    const overlay = page.getByTestId('instance-lock-overlay')
    await expect(overlay).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await page.getByTestId('unlock-password-input').fill(INSTANCE_PASSWORD)
    await page.getByTestId('unlock-button').click()
    await expect(overlay).toBeHidden({ timeout: NETWORK_ASSERT_TIMEOUT })

    // —— 往返验证：备份后新增的版本消失，备份时点版本保留 ——
    const versions = await page.evaluate(async () => {
      const r = await fetch('/api/resume-versions')
      return (await r.json()) as { versions: Array<{ name: string }> }
    })
    const names = versions.versions.map((v) => v.name)
    expect(names).toContain('备份时点版本')
    expect(names).not.toContain('备份后新增-不应残留')
  } finally {
    fs.rmSync(backupFile, { force: true })
  }
})
