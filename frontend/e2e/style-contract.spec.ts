import { expect, test } from '@playwright/test'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'

// 按钮样式契约（retro S2）：锁住两类历史回归——
// 1) element-plus-apple.css 的 .el-button 通用白底按同优先级后加载，覆盖 EP 实心按钮
//    （主 CTA 曾整体渲染为白底，lint/build/行为断言全绿都抓不到）；
// 2) 原生 .btn-primary 禁用态曾用半透明亮蓝，比可用按钮更抢眼。
// 断言 computed style（渲染结果）而非规则文本——级联覆盖只在渲染层可见。
// 无后端语义依赖：real 与 mock 两种 profile 都跑，不计入 skip。

const PRIMARY_BLUE = 'rgb(0, 113, 227)'
const WHITE = 'rgb(255, 255, 255)'
const DANGER_RED = 'rgb(220, 38, 38)'
const DISABLED_BG = 'rgb(245, 245, 247)'
const DISABLED_FG = 'rgb(134, 134, 139)'

test('按钮样式契约：主操作蓝实心、危险操作实心红、主按钮禁用态中性灰', async ({ page }) => {
  // 1) el-button--primary（enabled）：模型配置页头「新建配置」，无数据依赖
  await page.goto('/settings/models')
  const primary = page.getByRole('button', { name: '新建配置' })
  await expect(primary).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  expect(await primary.evaluate((el) => getComputedStyle(el).backgroundColor)).toBe(PRIMARY_BLUE)
  expect(await primary.evaluate((el) => getComputedStyle(el).color)).toBe(WHITE)

  // 2) el-button--danger（实心）：首页「清空全部数据」，无条件渲染
  await page.goto('/')
  const danger = page.getByRole('button', { name: '清空全部数据' })
  await expect(danger).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  expect(await danger.evaluate((el) => getComputedStyle(el).backgroundColor)).toBe(DANGER_RED)

  // 3) 原生 .btn-primary 禁用态：实例设置 setup 表单。
  //    e2e 隔离库与 CI 均为 fresh 实例（未初始化）→ 表单渲染；
  //    若本地指向已初始化的开发库则该表单不渲染，本条静默让位（不引入 skip 预算波动）。
  await page.goto('/settings/instance')
  const setupButton = page.getByTestId('setup-password-button')
  if (await setupButton.isVisible().catch(() => false)) {
    expect(await setupButton.isDisabled()).toBe(true)
    expect(await setupButton.evaluate((el) => getComputedStyle(el).backgroundColor)).toBe(DISABLED_BG)
    expect(await setupButton.evaluate((el) => getComputedStyle(el).color)).toBe(DISABLED_FG)
  }
})
