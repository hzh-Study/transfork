import { createServer, type Server } from 'node:http'
import { expect, test, type Page } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT } from './helpers'

/**
 * 工单 11：V2 生成任务生命周期与模板应用旅程（真后端 + 受控模型服务）。
 * 覆盖：连通性门禁（未测通 → 创建被拒且零外发）→ 模板选择 → 预览展示
 * 模板/接收服务/事实约束/身份过滤 → 生成；Base URL 变更后预览重新展示并
 * 重新确认；失败不自动重发、主动重试重放固定快照与模板并重新预览；
 * 离线（服务不可用）→ 连通性失败可见、门禁拦截、本地功能继续可用；
 * 求职文档模板选择生成与预览契约。
 * mock-api 不模拟这些外发旅程，相关用例显式 skip 并显示原因。
 */

test.describe.configure({ timeout: FILE_WALL_TIMEOUT })

type CapturedRequest = {
  authorization: string | undefined
  body: Record<string, unknown>
}

type ControlledModel = {
  baseUrl: string
  requests: CapturedRequest[]
  setFailNext: (value: boolean) => void
  close: () => Promise<void>
}

async function startControlledModel(): Promise<ControlledModel> {
  const requests: CapturedRequest[] = []
  let failNext = false
  const server: Server = createServer((request, response) => {
    const chunks: Buffer[] = []
    request.on('data', (chunk) => chunks.push(chunk))
    request.on('end', () => {
      requests.push({
        authorization: request.headers.authorization,
        body: JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown>,
      })
      if (failNext) {
        failNext = false
        response.statusCode = 500
        response.end('{"error":"internal"}')
        return
      }
      response.statusCode = 200
      response.setHeader('Content-Type', 'application/json')
      response.end(
        JSON.stringify({
          id: 'chatcmpl-v2-11',
          object: 'chat.completion',
          created: 1,
          model: 'controlled-model',
          choices: [
            {
              index: 0,
              message: {
                role: 'assistant',
                content: '星河科技｜高级工程师\n• 负责服务开发（受控输出）',
                finish_reason: 'stop',
              },
            },
          ],
        }),
      )
    })
  })
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('无法启动受控模型服务')
  return {
    baseUrl: `http://127.0.0.1:${address.port}/v1`,
    requests,
    setFailNext: (value: boolean) => {
      failNext = value
    },
    close: () =>
      new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve()))),
  }
}

const RAW_RESUME = [
  '# 张三',
  '',
  '## 工作经历',
  '2022-2024 星河科技｜后端工程师',
  '• 负责服务开发',
  '',
  '## 教育经历',
  '某大学｜计算机科学',
  '',
  '联系方式：13900001111',
].join('\n')

const TEMPLATE_RULES = '每段经历以结果开头'
const TEMPLATE_KEYWORD = '用户增长'
const PHONE = '13900001111'

async function clearAll(page: Page) {
  await page.goto('/')
  await page.evaluate(async () => {
    try {
      await fetch('/api/clear-all', { method: 'DELETE' })
    } catch {
      /* 无后端时由 skip 守卫处理 */
    }
  })
}

async function testConnection(page: Page, configName: string) {
  await page.goto('/settings/models')
  const config = page.getByRole('article', { name: configName })
  await expect(config).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await config.getByRole('button', { name: '测试连接' }).click()
  await page.getByRole('dialog', { name: '连接测试说明' }).getByRole('button', { name: '确认并测试' }).click()
}

/** 经 UI 建配置并选定；skipConnection = 门禁旅程故意不测通。 */
async function createConfigViaUi(page: Page, baseUrl: string, configName: string, skipConnection = false) {
  await page.goto('/settings/models')
  await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(configName)
  await page.getByLabel('Base URL').fill(baseUrl)
  await page.getByLabel('API Key').fill('sk-v2-11-e2e')
  await page.getByLabel('模型名称').fill('controlled-model')
  await page.getByRole('button', { name: '保存配置' }).click()
  const config = page.getByRole('article', { name: configName })
  await expect(config).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await config.getByRole('button', { name: '设为当前配置' }).click()
  await expect(config.getByText('当前配置')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  if (!skipConnection) {
    await config.getByRole('button', { name: '测试连接' }).click()
    await page.getByRole('dialog', { name: '连接测试说明' }).getByRole('button', { name: '确认并测试' }).click()
    await expect(page.getByRole('status')).toContainText('连接成功', { timeout: NETWORK_ASSERT_TIMEOUT })
  }
}

async function seedResumeIdentityTemplate(page: Page, templateName: string) {
  await page.evaluate(
    async ({ text, name, rules, keyword, phone }) => {
      await fetch('/api/resume/current', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ raw_text: text, version_name: name }),
      })
      await fetch('/api/identity-fields', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: 'phone', value: phone }),
      })
      await fetch('/api/templates', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name,
          optimization_rules: [rules],
          keyword_preferences: [keyword],
          expression_style: '克制、简洁',
        }),
      })
    },
    { text: RAW_RESUME, name: templateName, rules: TEMPLATE_RULES, keyword: TEMPLATE_KEYWORD, phone: PHONE },
  )
}

async function selectTemplate(page: Page, testId: string, templateName: string) {
  await page.getByTestId(testId).selectOption({ label: templateName })
}

const MOCK_SKIP = 'mock-api 不模拟工单 11 外发旅程，需要真实后端'

test(`工单11：连通性门禁、模板预览生成与 Base URL 变更重新确认`, async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  const server = await startControlledModel()
  const second = await startControlledModel()
  try {
    const templateName = `门禁模板-${Date.now()}`
    const configName = `工单11门禁配置-${Date.now()}`
    await clearAll(page)
    await createConfigViaUi(page, server.baseUrl, configName, true)
    await seedResumeIdentityTemplate(page, templateName)

    // —— 未测通：预览可用（本地组装），创建被拒且零外发 ——
    await page.goto('/interview')
    await expect(page.getByRole('heading', { name: '面试准备', level: 1 })).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await page.getByTestId('start-interview-button').click()
    const preview = page.getByRole('dialog', { name: '确认面试准备' })
    await expect(preview).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    // AC4：预览始终展示配置名称、Base URL 与模型名称
    await expect(preview.getByTestId('interview-service')).toContainText(configName, {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(preview.getByTestId('interview-service')).toContainText('127.0.0.1')
    await expect(preview.getByTestId('interview-service')).toContainText('controlled-model')
    // AC3：事实约束摘要随预览展示
    await expect(preview.getByTestId('interview-fact-constraints')).toContainText('不补造事实')
    // AC2：选择模板 → 预览展示模板
    await selectTemplate(page, 'interview-template-select', templateName)
    await expect(preview.getByTestId('interview-preview-template')).toContainText(templateName, {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    // AC4：身份默认过滤（补充上下文携带号码）
    await preview.getByTestId('interview-supplementary').fill(`联系电话 ${PHONE}，请优先联系`)
    await preview.getByTestId('interview-refresh-preview').click()
    await expect(preview.getByTestId('interview-final-text')).not.toContainText(PHONE, {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    // AC5：未测通 → 创建被拒，且没有任何外发
    await preview.getByRole('button', { name: '确认并发送' }).click()
    await expect(page.getByTestId('interview-error')).toContainText('连通性测试', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    expect(server.requests).toHaveLength(0)

    // 测通后放行；US232：连通性测试是最小请求，不携带简历/身份资料
    await testConnection(page, configName)
    await expect(page.getByRole('status')).toContainText('连接成功', { timeout: NETWORK_ASSERT_TIMEOUT })
    expect(server.requests).toHaveLength(1)
    const probe = JSON.stringify(server.requests[0]?.body)
    expect(probe).not.toContain('星河')
    expect(probe).not.toContain(PHONE)

    // 测通后重新进入：模板 + 生成；AC2 模板规则进入外发
    await page.goto('/interview')
    await page.getByTestId('start-interview-button').click()
    await expect(preview).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await selectTemplate(page, 'interview-template-select', templateName)
    await expect(preview.getByTestId('interview-preview-template')).toContainText(templateName, {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await preview.getByRole('button', { name: '确认并发送' }).click()
    await expect(page.getByText('面试准备记录已保存', { exact: true })).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    expect(server.requests).toHaveLength(2)
    const outbound = JSON.stringify(server.requests[1]?.body)
    expect(outbound).toContain(TEMPLATE_RULES)
    expect(outbound).toContain(TEMPLATE_KEYWORD)

    // AC4：Base URL 变更 → 预览展示新地址，重新确认（再次发送）后放行
    const newHost = second.baseUrl.replace('/v1', '')
    await page.goto('/settings/models')
    const edited = page.getByRole('article', { name: configName })
    await edited.getByRole('button', { name: '编辑' }).click()
    await page.getByLabel('Base URL').fill(second.baseUrl)
    await page.getByRole('button', { name: '保存配置' }).click()
    await expect(edited).toContainText(newHost, { timeout: NETWORK_ASSERT_TIMEOUT })

    await page.goto('/interview')
    await page.getByTestId('start-interview-button').click()
    await expect(preview).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(preview.getByTestId('interview-service')).toContainText(newHost, {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await preview.getByRole('button', { name: '确认并发送' }).click()
    await expect(page.getByText('面试准备记录已保存', { exact: true })).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    expect(second.requests).toHaveLength(1)
  } finally {
    await server.close()
    await second.close()
  }
})

test(`工单11：失败不自动重发，主动重试重放固定快照与模板并重新预览`, async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  const server = await startControlledModel()
  try {
    const templateName = `重试模板-${Date.now()}`
    const configName = `工单11重试配置-${Date.now()}`
    await clearAll(page)
    await createConfigViaUi(page, server.baseUrl, configName)
    server.setFailNext(true)
    await seedResumeIdentityTemplate(page, templateName)

    await page.goto('/interview')
    await page.getByTestId('start-interview-button').click()
    const preview = page.getByRole('dialog', { name: '确认面试准备' })
    await expect(preview).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await selectTemplate(page, 'interview-template-select', templateName)
    await preview.getByRole('button', { name: '确认并发送' }).click()

    // AC7：失败可见、不保存记录、不自动重发
    await expect(page.getByTestId('interview-task-error')).toContainText('模型服务错误', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(page.getByTestId('interview-record-item')).toHaveCount(0)
    const countAfterFailure = server.requests.filter((item) => item.body.stream === true).length
    expect(countAfterFailure).toBe(1)
    await page.waitForTimeout(1500)
    expect(server.requests.filter((item) => item.body.stream === true)).toHaveLength(1)

    // AC7：主动重试 → 重新预览（固定快照 + 模板快照 + 当前服务与配置版本）
    await page.getByTestId('interview-retry').click()
    await expect(preview).toContainText('重试重放固定快照与参数', { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(preview.getByTestId('interview-retry-template')).toContainText(templateName)
    await expect(preview).toContainText('配置版本')
    await expect(preview).toContainText('127.0.0.1')
    await page.getByTestId('interview-confirm-retry').click()
    await expect(page.getByText('面试准备记录已保存', { exact: true })).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    const business = server.requests.filter((item) => item.body.stream === true)
    expect(business).toHaveLength(2)
    const firstUser = JSON.stringify((business[0]?.body as { messages?: unknown[] }).messages)
    const secondUser = JSON.stringify((business[1]?.body as { messages?: unknown[] }).messages)
    expect(firstUser).toBe(secondUser) // 固定快照重放
    expect(secondUser).toContain(TEMPLATE_RULES)
  } finally {
    await server.close()
  }
})

test(`工单11：离线服务不可用 → 连通性失败可见、门禁拦截、本地功能可用`, async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  const templateName = `离线模板-${Date.now()}`
  const configName = `工单11离线配置-${Date.now()}`
  await clearAll(page)
  // 死端点：连通性测试必然失败（服务完全不可用）
  await createConfigViaUi(page, 'http://127.0.0.1:9/v1', configName, true)
  await testConnection(page, configName)
  await expect(page.getByRole('alert').first()).toContainText('无法连接服务', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  await seedResumeIdentityTemplate(page, templateName)

  // 模型入口：预览（本地）可用，发送被门禁拦截 → 不排队、不外发
  await page.goto('/interview')
  await page.getByTestId('start-interview-button').click()
  const preview = page.getByRole('dialog', { name: '确认面试准备' })
  await expect(preview).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(preview.getByTestId('interview-final-text')).toContainText('星河科技', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await preview.getByRole('button', { name: '确认并发送' }).click()
  await expect(page.getByTestId('interview-error')).toContainText('连通性测试', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  const running = await page.evaluate(async () => {
    const response = await fetch('/api/running-tasks')
    return (await response.json()) as { tasks: unknown[] }
  })
  expect(running.tasks).toHaveLength(0) // 不排队

  // 本地功能继续可用：模板页可读可写（不依赖模型服务）
  await page.goto('/settings/templates')
  await expect(page.getByTestId('templates-view')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await page.getByTestId('template-create-button').click()
  await page.getByTestId('template-name-input').fill(`离线新建-${Date.now()}`)
  await page.getByTestId('template-rules-input').fill('本地规则')
  await page.getByTestId('template-save-button').click()
  await expect(page.getByTestId('template-status')).toContainText('模板已保存', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
})

test(`工单11：求职文档模板选择生成与预览契约`, async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  const server = await startControlledModel()
  try {
    const templateName = `求职信模板-${Date.now()}`
    const configName = `工单11文档配置-${Date.now()}`
    await clearAll(page)
    await createConfigViaUi(page, server.baseUrl, configName)
    await seedResumeIdentityTemplate(page, templateName)

    await page.getByTestId('nav-job-documents').click()
    await expect(page.getByRole('heading', { name: '求职文档', level: 1 })).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await page.getByTestId('job-doc-type-cover_letter').check()
    await page.getByTestId('job-doc-title-input').fill('模板旅程求职信')
    await selectTemplate(page, 'job-doc-template-select', templateName)

    await page.getByTestId('job-doc-preview-button').click()
    const dialog = page.getByRole('dialog', { name: '发送预览' })
    await expect(dialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    // AC4：服务视图渲染配置名称/Base URL/模型（对象形态）
    await expect(dialog.getByTestId('job-doc-preview-service')).toContainText(configName, {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(dialog.getByTestId('job-doc-preview-service')).toContainText('127.0.0.1')
    await expect(dialog.getByTestId('job-doc-preview-service')).toContainText('controlled-model')
    // AC3：模板 + 事实约束随预览展示
    await expect(dialog.getByTestId('job-doc-preview-template')).toContainText(templateName)
    await expect(dialog.getByTestId('job-doc-fact-constraints')).toContainText('不补造事实')
    // AC4：身份默认过滤
    await expect(dialog.getByTestId('job-doc-outbound-text')).toContainText('[已过滤身份信息]', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(dialog.getByTestId('job-doc-outbound-text')).not.toContainText(PHONE)

    await dialog.getByTestId('confirm-job-doc-send').click()
    await expect(dialog.getByTestId('job-doc-task-success')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

    const business = server.requests.filter((item) => item.body.stream === true)
    expect(business).toHaveLength(1)
    const outbound = JSON.stringify(business[0]?.body)
    expect(outbound).toContain(TEMPLATE_RULES)
    expect(outbound).not.toContain(PHONE)
  } finally {
    await server.close()
  }
})
