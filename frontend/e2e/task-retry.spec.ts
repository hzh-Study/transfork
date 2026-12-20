import { createServer, type Server } from 'node:http'
import { expect, test, type Page } from '@playwright/test'

/** V1 空状态首次保存会先要求填写版本名称；版本已存在时无此对话框，直接保存。 */
async function handleFirstVersionDialog(page: Page, versionName: string) {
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

type ControlledModel = {
  baseUrl: string
  requestCount: () => number
}

// 受控模型服务：第一次请求返回 500（触发任务失败），之后返回成功结果。
const controlledModelTest = test.extend<{ controlledModel: ControlledModel }>({
  controlledModel: async ({}, use) => {
    let requests = 0
    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk: Buffer) => chunks.push(chunk))
      request.on('end', () => {
        requests += 1
        response.setHeader('Content-Type', 'application/json')
        if (requests === 1) {
          response.statusCode = 500
          response.end(JSON.stringify({ error: { message: 'controlled failure' } }))
          return
        }
        response.end(
          JSON.stringify({
            id: 'chatcmpl-retry-test',
            object: 'chat.completion',
            created: 1,
            model: 'controlled-model',
            choices: [
              {
                index: 0,
                message: { role: 'assistant', content: '星河科技｜高级工程师\n• 负责服务开发（重试后成功）' },
                finish_reason: 'stop',
              },
            ],
          }),
        )
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('无法启动可控 OpenAI-compatible 服务')
    await use({ baseUrl: `http://127.0.0.1:${address.port}/v1`, requestCount: () => requests })
    await new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())))
  },
})

controlledModelTest(
  '模型服务失败后任务进入 failed，用户可预览输入与配置并重试成功',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟模型服务失败旅程，需要真实后端')

    const configName = `重试旅程-${Date.now()}`
    const rawResume = [
      '# 张三',
      '',
      '## 工作经历',
      '星河科技｜工程师\n- 负责服务开发',
    ].join('\n')

    // 前序用例可能留下当前简历；本旅程从干净状态开始（V1 清空全部数据含简历版本）
    await page.goto('/')
    await page.evaluate(async () => {
      try { await fetch('/api/clear-all', { method: 'DELETE' }) } catch { /* 无后端时由 skip 守卫处理 */ }
    })

    await page.goto('/settings/models')
    await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible()
    await page.getByRole('button', { name: '新建配置' }).click()
    await page.getByLabel('配置名称').fill(configName)
    await page.getByLabel('Base URL').fill(controlledModel.baseUrl)
    await page.getByLabel('API Key').fill('sk-retry-e2e')
    await page.getByLabel('模型名称').fill('controlled-model')
    await page.getByRole('button', { name: '保存配置' }).click()
    const config = page.getByRole('article', { name: configName })
    await expect(config).toBeVisible()
    await config.getByRole('button', { name: '设为当前配置' }).click()
    await expect(config.getByText('当前配置')).toBeVisible()

    await page.goto('/')
    await page.getByLabel('原始简历文本').fill(rawResume)
    await page.getByRole('button', { name: '保存并解析' }).click()
    await handleFirstVersionDialog(page, '重试测试简历')
    await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toBeVisible()

    await page.getByRole('button', { name: '优化此条经历' }).click()
    const dialog = page.getByRole('dialog', { name: '确认单条经历优化' })
    await expect(dialog).toContainText('实际发送文本预览')
    await dialog.getByRole('button', { name: '确认并发送' }).click()

    // 第一次模型请求返回 500 → 任务失败
    // 已知瞬时抖动（2026-12-20 CI 一次，重跑即绿）：首轮偶发走传输层异常分支，
    // 类别显示「模型服务未返回完整结果」而非本行断言的「模型服务错误」。
    // 若复现：先查 httpx 与本 fixture 的500交互，禁止直接放宽本断言。
    await expect(dialog).toContainText('任务状态：failed', { timeout: 20000 })
    await expect(dialog).toContainText('模型服务错误')

    // 失败后出现重试入口
    const retryButton = dialog.getByRole('button', { name: '重试' })
    await expect(retryButton).toBeVisible()
    await retryButton.click()

    // 重试预览：原任务输入 + 当前选定模型配置（US76）
    await expect(dialog).toContainText('重试将创建新任务，原任务状态保留不变')
    await expect(dialog).toContainText('星河科技｜工程师')
    await expect(dialog).toContainText(controlledModel.baseUrl)
    await expect(dialog).toContainText('配置版本')

    await dialog.getByRole('button', { name: '确认重试' }).click()

    // 重试创建新任务，第二次模型请求成功
    await expect(dialog).toContainText('任务状态：succeeded', { timeout: 20000 })
    await expect(dialog).toContainText('重试后成功')

    expect(controlledModel.requestCount()).toBe(2)
  },
)
