import { createServer, type Server } from 'node:http'
import { expect, test } from '@playwright/test'

type CapturedRequest = {
  authorization: string | undefined
  url: string | undefined
  body: Record<string, unknown>
}

type ModelService = {
  baseUrl: string
  requests: CapturedRequest[]
  setFailure: (failure: boolean) => void
}

const modelServiceTest = test.extend<{ modelService: ModelService }>({
  modelService: async ({}, use) => {
    const requests: CapturedRequest[] = []
    let failure = false
    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk: Buffer) => chunks.push(chunk))
      request.on('end', () => {
        const body = JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown>
        requests.push({ authorization: request.headers.authorization, url: request.url, body })
        response.setHeader('Content-Type', 'application/json')
        if (failure) {
          response.statusCode = 401
          response.end(JSON.stringify({ error: { message: 'UPSTREAM-SECRET-LEAK-CHECK sk-test-secret-91 RESUME-LEAK-CHECK' } }))
          return
        }
        response.end(JSON.stringify({
          id: 'chatcmpl-controlled-test',
          object: 'chat.completion',
          created: 1,
          model: 'controlled-model',
          choices: [{ index: 0, message: { role: 'assistant', content: 'OK' }, finish_reason: 'stop' }],
        }))
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('Could not start controlled OpenAI-compatible service')
    await use({
      baseUrl: `http://127.0.0.1:${address.port}/v1`,
      requests,
      setFailure: (nextFailure) => { failure = nextFailure },
    })
    await new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve()))
  },
})

modelServiceTest('用户可以管理多套模型配置，连接测试只发送密钥和最小请求且错误脱敏', async ({ page, modelService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟模型配置旅程，需要真实后端')

  const firstKey = 'sk-test-secret-91'
  const secondKey = 'sk-test-secret-92'
  const firstName = `浏览器测试配置甲-${Date.now()}`
  const secondName = `浏览器测试配置乙-${Date.now()}`

  await page.goto('/settings/models')
  await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible()

  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(firstName)
  await page.getByLabel('Base URL').fill(modelService.baseUrl)
  await page.getByLabel('API Key').fill(firstKey)
  await page.getByLabel('模型名称').fill('controlled-model')
  await page.getByRole('button', { name: '保存配置' }).click()

  const firstConfig = page.getByRole('article', { name: firstName })
  await expect(firstConfig).toBeVisible()
  await expect(firstConfig.getByText('••••••••', { exact: true })).toBeVisible()
  // 保存成功后新建对话框关闭，表单（含 API Key 输入框）随之移除，明文不残留在页面上
  await expect(page.getByLabel('API Key')).toHaveCount(0)
  await expect(page.getByText(firstKey, { exact: false })).toHaveCount(0)

  await firstConfig.getByRole('button', { name: '测试连接' }).click()
  const confirmation = page.getByRole('dialog', { name: '连接测试说明' })
  // 覆盖 ticket 03 三项披露：发送 API Key 与最小测试请求、不发送简历、不替代简历外发确认
  await expect(confirmation).toContainText('会向目标模型服务发送 API Key 和最小测试请求')
  await expect(confirmation).toContainText('不会发送任何简历')
  await expect(confirmation).toContainText('不会授予简历外发授权')
  await confirmation.getByRole('button', { name: '确认并测试' }).click()
  await expect(page.getByRole('status')).toContainText('连接成功')
  expect(modelService.requests).toHaveLength(1)
  expect(modelService.requests[0]?.authorization).toBe(`Bearer ${firstKey}`)
  expect(modelService.requests[0]?.url).toBe('/v1/chat/completions')
  expect(modelService.requests[0]?.body).toMatchObject({
    model: 'controlled-model',
    messages: [{ role: 'user', content: 'Reply with exactly OK.' }],
  })
  expect(JSON.stringify(modelService.requests[0]?.body)).not.toContain('RESUME-LEAK-CHECK')

  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(secondName)
  await page.getByLabel('Base URL').fill(modelService.baseUrl)
  await page.getByLabel('API Key').fill(secondKey)
  await page.getByLabel('模型名称').fill('controlled-model')
  await page.getByRole('button', { name: '保存配置' }).click()

  const secondConfig = page.getByRole('article', { name: secondName })
  await expect(secondConfig).toBeVisible()
  await secondConfig.getByRole('button', { name: '设为当前配置' }).click()
  await expect(secondConfig.getByText('当前配置')).toBeVisible()
  await page.reload()
  await expect(page.getByRole('article', { name: secondName }).getByText('当前配置')).toBeVisible()

  await page.getByRole('article', { name: secondName }).getByRole('button', { name: '编辑' }).click()
  await page.getByLabel('模型名称').fill('controlled-model-edited')
  await expect(page.getByLabel('API Key')).toHaveValue('')
  await page.getByRole('button', { name: '保存配置' }).click()
  const editedSecondConfig = page.getByRole('article', { name: secondName })
  await expect(editedSecondConfig).toContainText('controlled-model-edited')
  await expect(editedSecondConfig.getByText('••••••••', { exact: true })).toBeVisible()
  await expect(editedSecondConfig.getByText('当前配置')).toBeVisible()
  await expect(page.getByText(secondKey, { exact: false })).toHaveCount(0)

  modelService.setFailure(true)
  await editedSecondConfig.getByRole('button', { name: '测试连接' }).click()
  await page.getByRole('dialog', { name: '连接测试说明' }).getByRole('button', { name: '确认并测试' }).click()
  // 页面同时渲染主错误与技术详情两个 role=alert，两者都包含错误类别
  await expect(page.getByRole('alert').first()).toContainText('认证失败')
  await page.getByRole('button', { name: '查看技术错误详情' }).click()
  await expect(page.getByText(/HTTP 401/)).toBeVisible()
  await expect(page.getByText(/UPSTREAM-SECRET-LEAK-CHECK|sk-test-secret-92|RESUME-LEAK-CHECK/)).toHaveCount(0)
  expect(modelService.requests).toHaveLength(2)
  expect(modelService.requests[1]?.authorization).toBe(`Bearer ${secondKey}`)
  expect(JSON.stringify(modelService.requests[1]?.body)).not.toContain('RESUME-LEAK-CHECK')

  // 卡片上还有“删除 API Key”按钮，需用 exact 匹配“删除”
  await page.getByRole('article', { name: firstName }).getByRole('button', { name: '删除', exact: true }).click()
  const deletion = page.getByRole('dialog', { name: '删除模型配置' })
  await expect(deletion).toContainText(firstName)
  await deletion.getByRole('button', { name: '确认删除' }).click()
  await expect(page.getByRole('article', { name: firstName })).toHaveCount(0)
  await expect(page.getByRole('article', { name: secondName }).getByText('当前配置')).toBeVisible()
})
