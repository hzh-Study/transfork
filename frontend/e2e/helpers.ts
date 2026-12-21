import type { Page } from '@playwright/test'

/** V1 空状态首次保存会先要求填写版本名称；版本已存在时无此对话框，直接保存。 */
export async function handleFirstVersionDialog(page: Page, versionName: string) {
  const count = await page
    .evaluate(async () => {
      try {
        return ((await (await fetch('/api/resume-versions')).json()) as { versions: unknown[] }).versions.length
      } catch {
        return -1
      }
    })
    .catch(() => -1)
  if (count !== 0) return
  const dialog = page.getByRole('dialog', { name: '先填写版本名称' })
  await dialog.waitFor({ state: 'visible' })
  await dialog.getByLabel('版本名称').fill(versionName)
  await dialog.getByRole('button', { name: '确认并保存' }).click()
  await dialog.waitFor({ state: 'hidden' })
}
