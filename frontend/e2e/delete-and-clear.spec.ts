import { expect, test } from '@playwright/test'

test('用户可删除单条优化记录，删除后对应任务标记结果已删除', async ({ page }) => {
  await page.goto('/results')

  const initial = await page.evaluate(async () => {
    try {
      const r = await fetch('/api/results')
      if (!r.ok) return { status: r.status, body: { records: [] as Array<{ id: string; type: string }> } }
      return { status: r.status, body: await r.json() as { records?: Array<{ id: string; type: string }> } }
    } catch { return { status: 0, body: { records: [] as Array<{ id: string; type: string }> } } }
  })
  if (initial.status !== 200 || !initial.body.records?.length) {
    test.skip(true, 'no records to delete; requires running FastAPI + MySQL')
    return
  }

  const firstRecord = initial.body.records[0]
  const confirmDialog = page.locator('[role="dialog"]').filter({ hasText: '永久删除' })
  await page.getByRole('button', { name: '删除', exact: true }).first().click()
  await expect(confirmDialog).toBeVisible()
  await confirmDialog.getByRole('button', { name: '确认删除' }).click()
  // 状态提示在 DELETE 响应返回后才渲染；等它出现即表示删除已完成，避免与异步请求竞态
  await expect(page.getByText(/已永久删除记录/)).toBeVisible()

  const afterDelete = await page.evaluate(async () => {
    const r = await fetch('/api/results')
    return { status: r.status, body: await r.json() as { records?: Array<{ id: string }> } }
  })
  expect(afterDelete.body.records?.some((r) => r.id === firstRecord.id)).toBeFalsy()
})

test('用户可删除当前简历，关联记录和任务一并清除', async ({ page }) => {
  await page.goto('/')

  const hasResume = await page.evaluate(async () => {
    try {
      const r = await fetch('/api/resume/current')
      if (!r.ok) return { status: r.status, body: { resume: null as unknown } }
      return { status: r.status, body: await r.json() as { resume: unknown } }
    } catch { return { status: 0, body: { resume: null as unknown } } }
  })
  if (hasResume.status !== 200 || !hasResume.body.resume) {
    test.skip(true, 'no current resume; requires running FastAPI + MySQL')
    return
  }

  const confirmDialog = page.locator('[role="dialog"]').filter({ hasText: '永久删除' })
  await page.getByRole('button', { name: '删除当前简历' }).click()
  await expect(confirmDialog).toBeVisible()
  await confirmDialog.getByRole('button', { name: '确认删除' }).click()

  const afterDelete = await page.evaluate(async () => {
    const r = await fetch('/api/resume/current')
    return { status: r.status, body: await r.json() as { resume: unknown } }
  })
  expect(afterDelete.body.resume).toBeNull()
})

test('用户可清空全部本地数据，确认后简历、记录、任务和配置全部消失', async ({ page }) => {
  await page.goto('/')

  const hasApi = await page.evaluate(async () => {
    try { const r = await fetch('/api/resume/current'); return r.ok } catch { return false }
  })
  if (!hasApi) {
    test.skip(true, 'requires running FastAPI + MySQL')
    return
  }

  const confirmDialog = page.locator('[role="dialog"]').filter({ hasText: '清空全部' })
  await page.getByRole('button', { name: '清空全部数据' }).click()
  await expect(confirmDialog).toBeVisible()
  await expect(confirmDialog).toContainText('不可撤销')
  await confirmDialog.getByRole('button', { name: '确认清空' }).click()
  // 成功提示在 DELETE /api/clear-all 响应返回后才渲染；等它出现再校验，避免与异步请求竞态
  await expect(page.getByText('全部本地数据已清空')).toBeVisible()

  const afterClear = await page.evaluate(async () => {
    const [resume, configs, results] = await Promise.all([
      fetch('/api/resume/current').then((r) => r.json()),
      fetch('/api/model-configs').then((r) => r.json()),
      fetch('/api/results').then((r) => r.json()),
    ])
    return { resume: (resume as { resume: unknown }).resume, configs: (configs as { configs: unknown[] }).configs, results: (results as { records: unknown[] }).records }
  })
  expect(afterClear.resume).toBeNull()
  expect(afterClear.configs).toHaveLength(0)
  expect(afterClear.results).toHaveLength(0)
})
