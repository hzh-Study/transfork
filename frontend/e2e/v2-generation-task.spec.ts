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

// 与 mock_openai_server 的 interview_ok / job_document_ok 同形：
// worker 按系统提示区分族，必须返回对应 JSON 契约，否则抽取失败。
const INTERVIEW_CONTENT = JSON.stringify({
  questions: [
    {
      category: 'resume_followup',
      question: '请介绍你在星河科技负责的服务开发工作。',
      star_points: ['任务：负责服务开发', '行动：设计并实现核心接口', '结果：服务按期上线'],
      reference_answer: '我在星河科技负责服务开发，按期完成核心接口交付。',
      needs_more_info: false,
    },
    {
      category: 'behavioral',
      question: '请分享一次你解决复杂技术难题的经历。',
      star_points: ['任务：定位线上不稳定问题', '行动：梳理链路并补充监控', '结果：故障率下降'],
      reference_answer: '我曾定位线上不稳定问题，通过链路梳理与监控补充解决了它。',
      needs_more_info: true,
    },
    {
      category: 'professional',
      question: 'FastAPI 的依赖注入在实际项目中如何使用？',
      star_points: ['概念：Depends 组合依赖', '实践：共享校验与会话'],
      reference_answer: 'FastAPI 通过 Depends 组合复用依赖函数。',
      needs_more_info: false,
    },
    {
      category: 'general',
      question: '你为什么想加入我们公司？',
      star_points: ['动机：方向匹配', '依据：岗位职责与经历重合'],
      reference_answer: '我的经历与岗位职责重合，希望在该方向持续深入。',
      needs_more_info: false,
    },
  ],
  advice: '面试前请按 STAR 结构完整演练每道题，并核对简历中的时间线和数字。',
})

const JOB_DOCUMENT_CONTENT = JSON.stringify({
  document: '尊敬的招聘经理：\n\n我在星河科技负责服务开发，希望申请贵司职位。\n\n此致\n敬礼',
  unverified: [{ quote: '希望申请贵司职位', reason: '输入资料未包含该申请结论' }],
})

function contentForRequest(body: Record<string, unknown>): string {
  const messages = body.messages as Array<{ role: string; content: string }> | undefined
  const system = String(messages?.find((item) => item.role === 'system')?.content ?? '')
  return system.includes('面试') ? INTERVIEW_CONTENT : JOB_DOCUMENT_CONTENT
}

async function startControlledModel(): Promise<ControlledModel> {
  const requests: CapturedRequest[] = []
  let failNext = false
  const server: Server = createServer((request, response) => {
    const chunks: Buffer[] = []
    request.on('data', (chunk) => chunks.push(chunk))
    request.on('end', () => {
      const body = JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown>
      requests.push({
        authorization: request.headers.authorization,
        body,
      })
      if (failNext) {
        failNext = false
        response.statusCode = 500
        response.end('{"error":"internal"}')
        return
      }
      response.statusCode = 200
      const content = contentForRequest(body)
      // 非流式（连通性测试）回 JSON；流式任务回 SSE + [DONE]（与 mock_openai 同形）
      if (!body.stream) {
        response.setHeader('Content-Type', 'application/json')
        response.end(
          JSON.stringify({
            id: 'chatcmpl-v2-11-nonstream',
            object: 'chat.completion',
            created: 1,
            model: 'controlled-model',
            choices: [{ index: 0, message: { role: 'assistant', content: 'OK', finish_reason: 'stop' } }],
          }),
        )
        return
      }
      response.setHeader('Content-Type', 'text/event-stream')
      response.setHeader('Cache-Control', 'no-cache')
      const step = Math.max(1, Math.floor(content.length / 6))
      for (let index = 0; index < content.length; index += step) {
        const chunk = JSON.stringify({ choices: [{ delta: { content: content.slice(index, index + step) } }] })
        response.write(`data: ${chunk}\n\n`)
      }
      response.write('data: [DONE]\n\n')
      response.end()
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

/** 申请一个刚关闭的端口：连接必然被拒绝（本机 127.0.0.1:9 可能有监听，不可靠）。 */
async function closedPortUrl(): Promise<string> {
  const probe = createServer(() => undefined)
  await new Promise<void>((resolve) => probe.listen(0, '127.0.0.1', resolve))
  const address = probe.address()
  if (!address || typeof address === 'string') throw new Error('无法分配探测端口')
  await new Promise<void>((resolve, reject) => probe.close((error) => (error ? reject(error) : resolve())))
  return `http://127.0.0.1:${address.port}/v1`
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
  // 已关闭端点：连通性测试必然失败（服务完全不可用）
  const deadUrl = await closedPortUrl()
  await createConfigViaUi(page, deadUrl, configName, true)
  await testConnection(page, configName)
  // 失败类别随宿主网络环境不同（直连被拒=无法连接服务；系统代理=服务暂不可用），
  // 稳定信号是「连接失败」前缀 + 失败类别 alert 可见，而不是具体类别文案
  await expect(page.getByRole('status')).toContainText('连接失败', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(page.getByRole('alert').first()).toBeVisible()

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

// AC5（工单 13）：从未配置任何模型时，模型入口显示不可用并说明原因，
// 本地功能（模板管理）继续可用，且不产生排队任务、不外发。
test(`工单13：未配置模型 → 模型入口显示不可用、本地功能可用、零排队`, async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  await clearAll(page)
  await seedResumeIdentityTemplate(page, `无配置模板-${Date.now()}`)

  // 模型入口不可用：发起按钮禁用 + 提示说明需要模型配置
  await page.goto('/interview')
  await expect(page.getByRole('heading', { name: '面试准备', level: 1 })).toBeVisible({
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(page.getByText('请先选择模型配置。')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('start-interview-button')).toBeDisabled()

  // 零排队：没有任何任务被创建或挂起
  const running = await page.evaluate(async () => {
    const response = await fetch('/api/running-tasks')
    return (await response.json()) as { tasks: unknown[] }
  })
  expect(running.tasks).toHaveLength(0)

  // 本地功能继续可用：模板页可读可写（不依赖模型服务与模型配置）
  await page.goto('/settings/templates')
  await expect(page.getByTestId('templates-view')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await page.getByTestId('template-create-button').click()
  await page.getByTestId('template-name-input').fill(`无配置新建-${Date.now()}`)
  await page.getByTestId('template-rules-input').fill('本地规则')
  await page.getByTestId('template-save-button').click()
  await expect(page.getByTestId('template-status')).toContainText('模板已保存', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
})
