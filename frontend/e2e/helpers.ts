import type { Page } from '@playwright/test'

// 可控模型服务共享样板（见 mock-model.ts 注释）；re-export 供各 spec 统一从 helpers 导入。
export { openAiCompletionJson, startControlledModelServer, writeSseCompletion } from './mock-model'
export type { ControlledModelHandler, ControlledModelServer } from './mock-model'

/**
 * 断言预算族（docs/e2e.md）：点击/提交等「跟随网络」的动作之后的状态断言统一用
 * NETWORK_ASSERT_TIMEOUT——本机主仓实测浏览器→vite→后端往返在宿主扫描窗可达
 * 25-35s，默认 5s 必然误报；45s ≈ 1.3× 实测最坏。
 */
export const NETWORK_ASSERT_TIMEOUT = 45_000

/**
 * 单文件 describe 聚合墙：须 ≥ 文件内各断言预算之和（慢宿主下多段 45s 串联）。
 * 新 spec 直接引用本常量，不再自造墙值。
 */
export const FILE_WALL_TIMEOUT = 300_000

/** V1 空状态首次保存会先要求填写版本名称；版本已存在时无此对话框，直接保存。 */
export async function handleFirstVersionDialog(page: Page, versionName: string) {
  const response = await page.evaluate(async () => {
    const result = await fetch('/api/resume-versions')
    return { status: result.status, body: await result.json() as { versions?: unknown[] } }
  })
  if (response.status !== 200 || !Array.isArray(response.body.versions)) {
    throw new Error(`读取简历版本失败（HTTP ${response.status}），无法判断是否需要首次建版。`)
  }
  if (response.body.versions.length !== 0) return
  const dialog = page.getByRole('dialog', { name: '先填写版本名称' })
  await dialog.waitFor({ state: 'visible' })
  await dialog.getByLabel('版本名称').fill(versionName)
  await dialog.getByRole('button', { name: '确认并保存' }).click()
  await dialog.waitFor({ state: 'hidden' })
}
