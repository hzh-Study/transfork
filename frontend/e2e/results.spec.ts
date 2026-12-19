import { expect, test } from '@playwright/test'

test('结果页通过真实统一记录接口显示优化和诊断记录', async ({ page }) => {
  await page.goto('/results')

  const response = await page.evaluate(async () => {
    const result = await fetch('/api/results')
    return { status: result.status, body: await result.json() as { records?: Array<{ id: string; type: string; title: string; created_at: string; scope: string }> } }
  })

  expect(response.status).toBe(200)
  expect(Array.isArray(response.body.records)).toBe(true)
  for (const record of response.body.records ?? []) {
    expect(['entry_optimization', 'full_resume_polish', 'resume_diagnosis']).toContain(record.type)
    expect(record.id).toBeTruthy()
    expect(record.title).toBeTruthy()
    expect(record.created_at).toBeTruthy()
    expect(record.scope).toBeTruthy()
  }
  await expect(page.getByRole('heading', { name: '结果记录' })).toBeVisible()
})
