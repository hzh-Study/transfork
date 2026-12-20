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

type CapturedRequest = {
  authorization: string | undefined
  url: string | undefined
  body: Record<string, unknown>
}

type ModelService = {
  baseUrl: string
  requests: CapturedRequest[]
}

const modelServiceTest = test.extend<{ modelService: ModelService }>({
  modelService: async ({}, use) => {
    const requests: CapturedRequest[] = []
    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk: Buffer) => chunks.push(chunk))
      request.on('end', () => {
        const body = JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown>
        requests.push({ authorization: request.headers.authorization, url: request.url, body })
        response.setHeader('Content-Type', 'application/json')
        response.end(JSON.stringify({
          id: 'chatcmpl-full-polish-test',
          object: 'chat.completion',
          created: 1,
          model: 'controlled-model',
          choices: [{
            index: 0,
            message: {
              role: 'assistant',
              content: '## 工作经历\n星河科技｜高级工程师\n• 负责服务开发\n\n## 未识别内容\n补充说明：开源贡献经历',
            },
            finish_reason: 'stop',
          }],
        }))
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('无法启动可控 OpenAI-compatible 服务')
    await use({ baseUrl: `http://127.0.0.1:${address.port}/v1`, requests })
    await new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve()))
  },
})

modelServiceTest('全文润色预览并发送当前简历，默认过滤身份信息且原样保留实际发送的未识别内容', async ({ page, modelService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟全文润色旅程，需要真实后端')

  const apiKey = 'sk-full-polish-test'
  const configName = `全文润色测试-${Date.now()}`
  const rawResume = [
    '# 张三',
    '',
    '## 个人信息',
    '张三\n邮箱：zhangsan@example.com\n电话：13800138000',
    '',
    '## 工作经历',
    '星河科技｜工程师\n- 负责服务开发',
    '',
    '## 自定义补充',
    '补充说明：开源贡献经历',
  ].join('\n')

  // 前序用例可能留下当前简历；本旅程从干净状态开始（V1 清空全部数据含简历版本）
  await page.goto('/')
  await page.evaluate(async () => {
    try { await fetch('/api/clear-all', { method: 'DELETE' }) } catch { /* 无后端时由真实后端用例的 skip 守卫处理 */ }
  })

  await page.goto('/settings/models')
  await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible()
  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(configName)
  await page.getByLabel('Base URL').fill(modelService.baseUrl)
  await page.getByLabel('API Key').fill(apiKey)
  await page.getByLabel('模型名称').fill('controlled-model')
  await page.getByRole('button', { name: '保存配置' }).click()
  const config = page.getByRole('article', { name: configName })
  await expect(config).toBeVisible()
  await config.getByRole('button', { name: '设为当前配置' }).click()
  await expect(config.getByText('当前配置')).toBeVisible()

  await page.goto('/')
  await page.getByLabel('原始简历文本').fill(rawResume)
  await page.getByRole('button', { name: '保存并解析' }).click()
  await handleFirstVersionDialog(page, '全文润色测试简历')
  await expect(page.getByRole('button', { name: '全文润色' })).toBeVisible()
  await page.getByRole('button', { name: '全文润色' }).click()

  const preview = page.getByRole('dialog', { name: '确认全文润色' })
  await expect(preview).toContainText(modelService.baseUrl)
  await expect(preview).toContainText('当前结构化简历的全部模块和本次实际发送的未识别内容')
  await expect(preview).toContainText('模型服务方数据处理政策')
  await expect(preview).toContainText('潜在费用')
  await expect(preview).toContainText('补充说明：开源贡献经历')
  await expect(preview).not.toContainText('zhangsan@example.com')
  await expect(preview).not.toContainText('13800138000')
  await expect(preview).toContainText('[已过滤身份信息]')
  await expect(preview).not.toContainText('张三')

  await preview.getByRole('button', { name: '确认并发送' }).click()
  await expect(preview).toContainText('succeeded')
  await expect(preview).toContainText('补充说明：开源贡献经历')
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue(/星河科技｜工程师/)

  expect(modelService.requests).toHaveLength(1)
  expect(modelService.requests[0]?.authorization).toBe(`Bearer ${apiKey}`)
  expect(modelService.requests[0]?.url).toBe('/v1/chat/completions')
  const requestBody = JSON.stringify(modelService.requests[0]?.body)
  expect(requestBody).toContain('星河科技｜工程师')
  expect(requestBody).toContain('补充说明：开源贡献经历')
  expect(requestBody).not.toContain('zhangsan@example.com')
  expect(requestBody).not.toContain('13800138000')
  expect(requestBody).not.toContain('张三')
})
