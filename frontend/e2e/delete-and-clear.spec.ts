import { createServer, type Server } from 'node:http'
import { expect, test, type Page } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT } from './helpers'


// 主仓插桩实测（final-final）：冷 vite 导航可 >60s、确认步骤停滞 ~35s、
// 影响预览往返 15.3s——聚合墙与网络跟随断言统一引用 helpers.ts 预算族
// （墙 ≥ 各断言预算之和），真实挂起依旧有界。
test.describe.configure({ timeout: FILE_WALL_TIMEOUT })

/** 任意请求都回固定优化结果（与 resume-versions 的受控服务同形）。 */
async function startControlledModel(): Promise<{ baseUrl: string; close: () => Promise<void> }> {
  const server: Server = createServer((request, response) => {
    const chunks: Buffer[] = []
    request.on('data', (chunk) => chunks.push(chunk))
    request.on('end', () => {
      response.setHeader('Content-Type', 'application/json')
      response.end(
        JSON.stringify({
          id: 'chatcmpl-delete-record-seed',
          object: 'chat.completion',
          created: 1,
          model: 'controlled-model',
          choices: [
            {
              index: 0,
              message: { role: 'assistant', content: '星河科技｜资深工程师\n• 负责服务开发（优化结果）' },
              finish_reason: 'stop',
            },
          ],
        }),
      )
    })
  })
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('无法启动可控模型服务')
  return {
    baseUrl: `http://127.0.0.1:${address.port}/v1`,
    close: () => new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve()))),
  }
}

/**
 * 确保结果页至少有一条优化记录（工单 13：本用例原先依赖套件顺序留下的数据，
 * 两套件都静默跳过 → 覆盖缺口）。空则经 API 播种：建简历 → 建配置并选定/确认外发
 * → 起优化任务 → 轮询记录落库。真实后端由受控模型服务供稿；mock 任务即成即落记录。
 */
async function ensureOptimizationRecord(page: Page): Promise<void> {
  const server = await startControlledModel()
  try {
    // 先导航到应用源：about:blank 上相对 URL 的 fetch 无法解析
    await page.goto('/')
    const outcome = await page.evaluate(async (baseUrl) => {
      const bad = (action: string, status: number, detail?: string) => ({ action, status, detail })
      const gate = await fetch('/api/results')
      if (!gate.ok) return bad('gate', gate.status)
      const existing = ((await gate.json()).records ?? []) as unknown[]
      if (existing.length > 0) return { action: 'exists', status: 200 }

      const put = await fetch('/api/resume/current', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          raw_text: '## 工作经历\n\n星河科技｜工程师\n- 负责服务开发\n\n## 技能清单\n\nPython、FastAPI',
          version_name: `删除旅程版本-${Date.now()}`,
        }),
      })
      if (!put.ok) return bad('resume', put.status, await put.text())
      const rawRevision = ((await put.json()).resume as { rawRevision: number }).rawRevision

      const configResp = await fetch('/api/model-configs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: `删除旅程配置-${Date.now()}`,
          base_url: baseUrl,
          model_name: 'controlled-model',
          api_key: 'sk-delete-record-seed',
        }),
      })
      if (!configResp.ok) return bad('config', configResp.status, await configResp.text())
      const configId = ((await configResp.json()).config as { id: number }).id
      await fetch(`/api/model-configs/${configId}/select`, { method: 'POST' })
      await fetch(`/api/model-configs/${configId}/confirm-resume-outbound`, { method: 'POST' })

      const taskResp = await fetch('/api/optimization-tasks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          raw_revision: rawRevision,
          section_type: 'work_experience',
          entry_index: 0,
          entry_text: '星河科技｜工程师\n- 负责服务开发',
          config_id: configId,
        }),
      })
      if (!taskResp.ok) return bad('task', taskResp.status, await taskResp.text())
      const taskId = ((await taskResp.json()).task_id ?? null) as string | null
      if (!taskId) return bad('task-id', 0)
      const startResp = await fetch(`/api/optimization-tasks/${taskId}/start`, { method: 'POST' })
      if (!startResp.ok) return bad('start', startResp.status, await startResp.text())

      // 真实后端 worker 异步落记录；mock 即时。45s（90×500ms）≈ NETWORK_ASSERT_TIMEOUT。
      for (let i = 0; i < 90; i += 1) {
        const results = await fetch('/api/results')
        if (results.ok) {
          const records = ((await results.json()).records ?? []) as unknown[]
          if (records.length > 0) return { action: 'seeded', status: 200 }
        }
        await new Promise((resolve) => setTimeout(resolve, 500))
      }
      return bad('timeout', 0)
    }, server.baseUrl)

    if (outcome.status === 423) {
      test.skip(true, '实例已锁定，无法播种优化记录（需先解锁）')
      return
    }
    expect(outcome, `优化记录播种失败：${JSON.stringify(outcome)}`).toMatchObject({
      action: expect.stringMatching(/^(exists|seeded)$/),
    })
  } finally {
    await server.close()
  }
}

test('用户可删除单条优化记录，删除后对应任务标记结果已删除', async ({ page }) => {
  await ensureOptimizationRecord(page)
  await page.goto('/results')

  const initial = await page.evaluate(async () => {
    const r = await fetch('/api/results')
    return { status: r.status, body: await r.json() as { records?: Array<{ id: string; type: string }> } }
  })
  expect(initial.status).toBe(200)
  expect(initial.body.records?.length ?? 0).toBeGreaterThan(0)

  const firstRecord = initial.body.records![0]
  const confirmDialog = page.locator('[role="dialog"]').filter({ hasText: '永久删除' })
  await page.getByRole('button', { name: '删除', exact: true }).first().click()
  await expect(confirmDialog).toBeVisible()
  await confirmDialog.getByRole('button', { name: '确认删除' }).click()
  // 状态提示在 DELETE 响应返回后才渲染；主仓停滞实测达 ~35s——等待30s（≈2×最坏）
  await expect(page.getByText(/已永久删除记录/)).toBeVisible({ timeout: 30000 })

  const afterDelete = await page.evaluate(async () => {
    const r = await fetch('/api/results')
    return { status: r.status, body: await r.json() as { records?: Array<{ id: string }> } }
  })
  expect(afterDelete.body.records?.some((r) => r.id === firstRecord.id)).toBeFalsy()
})

test('用户可删除当前简历版本，关联记录和任务一并清除（至少保留一份）', async ({ page }) => {
  await page.goto('/')

  const hasApi = await page.evaluate(async () => {
    try { const r = await fetch('/api/health'); return r.ok } catch { return false }
  })
  if (!hasApi) {
    test.skip(true, 'requires running FastAPI + MySQL')
    return
  }

  // V1 归一化：清空后建立一份有内容的简历版本 + 一份备份版本，再删除当前（有内容的）版本
  await page.evaluate(async () => {
    await fetch('/api/clear-all', { method: 'DELETE' })
    await fetch('/api/resume/current', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ raw_text: '## 技能清单\n\n测试技能', version_name: '待删除版本' }),
    })
    await fetch('/api/resume-versions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '备份版本' }),
    })
    const list = await (await fetch('/api/resume-versions')).json() as { versions: Array<{ id: number; name: string }> }
    const target = list.versions.find((v) => v.name === '待删除版本')
    if (target) await fetch(`/api/resume-versions/${target.id}/select`, { method: 'POST' })
  })
  // 重新加载让页面状态与归一化后的数据一致
  await page.reload()

  // 删除前显示该版本及将一并删除的关联数据（工单 01 第 19 条）。
  // 主仓插桩实测：vite 事件循环可冻结 ~15.3s（proxyReq→proxyRes），影响预览
  // 因此可能 >15s 才渲染「永久删除」文案——断言不变，等待放宽到30s（≈2×实测最坏）。
  const confirmDialog = page.locator('[role="dialog"]').filter({ hasText: '永久删除' })
  await page.getByRole('button', { name: '删除当前简历' }).click()
  await expect(confirmDialog).toBeVisible({ timeout: 30000 })
  await expect(confirmDialog).toContainText('待删除版本')
  await expect(confirmDialog).toContainText('优化记录')
  await expect(confirmDialog).toContainText('生成任务')
  await confirmDialog.getByRole('button', { name: '确认删除' }).click()
  // 删除成功提示在 DELETE 响应返回后才渲染。主仓插桩实测：5次重发后孤本
  // 响应到达于 ~25-35s（30s 预算下 C1/Q1/W1 全红、M1 快照显示 toast 恰在
  // 超时后出现）——等待45s（≥1.3×实测最坏到达），断言内容不变
  await expect(page.getByText('当前简历及其关联数据已永久删除。')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  const afterDelete = await page.evaluate(async () => {
    const versions = await (await fetch('/api/resume-versions')).json() as { versions: Array<{ name: string }> }
    const resume = await (await fetch('/api/resume/current')).json() as { resume: unknown }
    const results = await (await fetch('/api/results')).json() as { records: unknown[] }
    return { names: versions.versions.map((v) => v.name), resume: resume.resume, records: results.records }
  })
  // 被删版本及其关联数据全部消失；剩余备份版本（空白）自动成为当前选中
  expect(afterDelete.names).toEqual(['备份版本'])
  expect(afterDelete.resume).toBeNull()
  expect(afterDelete.records).toHaveLength(0)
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
  // 成功提示在 DELETE /api/clear-all 响应返回后才渲染；主仓实测5次重发后
  // 响应 ~25-35s 才到达（30s 预算红）——等待45s（≥1.3×实测最坏），断言不变
  await expect(page.getByText('全部本地数据已清空')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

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
