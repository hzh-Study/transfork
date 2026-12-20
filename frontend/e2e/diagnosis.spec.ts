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
  body: Record<string, unknown>
}

type DiagnosisService = {
  baseUrl: string
  requests: CapturedRequest[]
  setInsufficient: (value: boolean) => void
}

const diagnosisFixture = test.extend<{ diagnosisService: DiagnosisService }>({
  diagnosisService: async ({}, use) => {
    const requests: CapturedRequest[] = []
    let insufficient = false
    const baseDimensions = [
      {
        key: 'structure_completeness',
        name: '结构完整性',
        score: 72,
        evidence: ['已识别工作经历、教育经历和技能清单；项目经历为空。'],
        basis: '按标准模块和可定位经历条目检查内容是否形成可阅读结构；空模块作为当前简历缺项记录。',
      },
      {
        key: 'quantified_content',
        name: '内容量化程度',
        score: 64,
        evidence: ['工作经历包含“提升转化率 18%”这一可核对数字，但另一条经历没有结果指标。'],
        basis: '只依据简历中明确出现的数字、比例、规模、时间或可核对结果判断；没有依据的地方标为待补充。',
      },
      {
        key: 'professional_language',
        name: '语言专业性',
        score: 80,
        evidence: ['经历使用“负责”“优化”等动作表达，仍有一处“熟悉各种工作”的泛化表述。'],
        basis: '观察表达是否具体、清晰、使用与经历相符的动作和结果语言；不推断岗位胜任度。',
      },
    ]
    const diagnosisIssues = [
      {
        priority: 'high',
        location: '项目经历',
        problem: '当前没有可识别的项目经历条目。',
        reason: '该模块缺少可供核对的内容，影响简历结构表达的完整性。',
        suggestion: '如有相关项目，请补充项目背景、个人职责和可核对结果；没有相关经历时保留缺项说明。',
      },
      {
        priority: 'medium',
        location: '工作经历 · 条目 2',
        problem: '经历描述缺少明确结果或规模。',
        reason: '现有文字只能判断做过的工作，无法判断影响范围。',
        suggestion: '补充在事实支持下可核对的数量、比例、时间或结果。',
      },
      {
        priority: 'low',
        location: '工作经历 · 条目 2',
        problem: '存在泛化表达。',
        reason: '“熟悉各种工作”没有说明具体动作或产出。',
        suggestion: '替换为与实际经历相符的具体动作和结果描述。',
      },
    ]

    function diagnosis(): string {
      const dimensions = baseDimensions.map((dimension) => {
        if (insufficient && dimension.key === 'quantified_content') {
          return { ...dimension, score: null, evidence: ['当前简历缺少足够可核对的数量或结果描述，无法进行量化程度判断。'], basis: '只有无法从发送内容判断时才标记信息不足；简历缺项本身仍按固定可观察标准评估。' }
        }
        return dimension
      })
      return JSON.stringify({
        dimensions,
        overall_score: insufficient ? null : 72,
        overall_explanation: insufficient ? '任一维度信息不足时不计算综合分。' : '综合分仅在三个维度均可判断时显示，为三个维度分数的算术平均值。',
        issues: diagnosisIssues,
        disclaimer: '以上评分、优先级和建议基于本次发送的当前简历内容，仅作辅助判断，不是招聘结果预测。',
      })
    }

    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk: Buffer) => chunks.push(chunk))
      request.on('end', () => {
        const body = JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown>
        requests.push({ authorization: request.headers.authorization, body })
        response.statusCode = 200
        response.setHeader('Content-Type', 'text/event-stream')
        response.setHeader('Cache-Control', 'no-cache')
        response.write(`data: ${JSON.stringify({ choices: [{ delta: { content: diagnosis() } }] })}\n\n`)
        response.write('data: [DONE]\n\n')
        response.end()
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('无法启动可控 OpenAI-compatible 服务')

    await use({ baseUrl: `http://127.0.0.1:${address.port}/v1`, requests, setInsufficient: (value) => { insufficient = value } })
    await new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve()))
  },
})

diagnosisFixture('用户可以预览并完成全文诊断，保存三维证据和独立诊断记录', async ({ page, diagnosisService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟诊断旅程，需要真实后端')

  const configName = `诊断测试配置-${Date.now()}`
  const apiKey = 'sk-diagnosis-test-secret'

  await page.goto('/settings/models')
  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(configName)
  await page.getByLabel('Base URL').fill(diagnosisService.baseUrl)
  await page.getByLabel('API Key').fill(apiKey)
  await page.getByLabel('模型名称').fill('controlled-diagnosis-model')
  await page.getByRole('button', { name: '保存配置' }).click()
  const config = page.getByRole('article', { name: configName })
  await expect(config).toBeVisible()
  await config.getByRole('button', { name: '设为当前配置' }).click()

  await page.goto('/')
  await page.getByLabel('原始简历文本').fill([
    '# 张三',
    '邮箱：zhangsan@example.com',
    '',
    '## 工作经历',
    '2022-2024 星河科技｜后端工程师',
    '• 负责订单服务，提升转化率 18%',
    '',
    '2020-2022 云杉科技｜工程师',
    '• 熟悉各种工作',
    '',
    '## 教育经历',
    '某大学｜计算机科学',
    '',
    '## 技能清单',
    'Python、TypeScript',
    '',
    '## 未归类标题',
    '保留的未识别片段',
  ].join('\n'))
  await page.getByRole('button', { name: /保存并解析/ }).click()
  await handleFirstVersionDialog(page, '诊断测试简历')
  await expect(page.getByRole('button', { name: '全文诊断' })).toBeVisible()

  // 首页按钮跳转到 /diagnosis；诊断页的“全文诊断”按钮才打开预览对话框
  await page.getByRole('button', { name: '全文诊断' }).click()
  await expect(page.getByRole('heading', { name: '全文诊断', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: '全文诊断' }).click()
  const preview = page.getByRole('dialog', { name: '确认全文诊断' })
  await expect(preview).toBeVisible()
  await expect(preview).toContainText('当前结构化简历和未识别内容')
  await expect(preview).toContainText('[已过滤身份信息]')
  await expect(preview).toContainText('保留的未识别片段')
  await expect(preview).not.toContainText('zhangsan@example.com')
  await preview.getByRole('button', { name: '确认并发送' }).click()

  await expect(page.getByText('诊断记录已保存', { exact: true })).toBeVisible()
  await expect(page.getByText('结构完整性').last()).toBeVisible()
  await expect(page.getByText('内容量化程度').last()).toBeVisible()
  await expect(page.getByText('语言专业性').last()).toBeVisible()
  await expect(page.getByText('项目经历').last()).toBeVisible()
  await expect(page.getByLabel('诊断结果').getByText('不是招聘结果预测')).toBeVisible()

  expect(diagnosisService.requests).toHaveLength(1)
  expect(diagnosisService.requests[0]?.authorization).toBe(`Bearer ${apiKey}`)
  const requestBody = JSON.stringify(diagnosisService.requests[0]?.body)
  expect(requestBody).toContain('保留的未识别片段')
  expect(requestBody).toContain('[已过滤身份信息]')
  expect(requestBody).not.toContain('zhangsan@example.com')
  expect(diagnosisService.requests[0]?.body).toMatchObject({
    model: 'controlled-diagnosis-model',
    stream: true,
  })
})

diagnosisFixture('任一维度信息不足时不计算综合分', async ({ page, diagnosisService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟诊断旅程，需要真实后端')

  const configName = `信息不足配置-${Date.now()}`
  diagnosisService.setInsufficient(true)

  // 前序用例可能留下当前简历；本旅程从干净状态开始（V1 清空全部数据含简历版本）
  await page.goto('/')
  await page.evaluate(async () => {
    try { await fetch('/api/clear-all', { method: 'DELETE' }) } catch { /* 无后端时忽略 */ }
  })

  await page.goto('/settings/models')
  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(configName)
  await page.getByLabel('Base URL').fill(diagnosisService.baseUrl)
  await page.getByLabel('API Key').fill('sk-insufficient-test')
  await page.getByLabel('模型名称').fill('controlled-diagnosis-model')
  await page.getByRole('button', { name: '保存配置' }).click()
  await page.getByRole('article', { name: configName }).getByRole('button', { name: '设为当前配置' }).click()

  await page.goto('/')
  await page.getByLabel('原始简历文本').fill('## 工作经历\n某公司｜工程师\n• 负责开发')
  await page.getByRole('button', { name: /保存并解析/ }).click()
  await handleFirstVersionDialog(page, '信息不足测试简历')
  // 首页按钮跳转到 /diagnosis；诊断页的“全文诊断”按钮才打开预览对话框
  await page.getByRole('button', { name: '全文诊断' }).click()
  await expect(page.getByRole('heading', { name: '全文诊断', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: '全文诊断' }).click()
  await page.getByRole('dialog', { name: '确认全文诊断' }).getByRole('button', { name: '确认并发送' }).click()

  await expect(page.getByText('内容量化程度').last()).toBeVisible()
  await expect(page.getByText('信息不足', { exact: true }).last()).toBeVisible()
  await expect(page.getByText('任一维度信息不足时不计算综合分')).toBeVisible()
  // 不显示任何计算出的综合分数值（UI 可显示“综合分：信息不足，不计算”的状态说明）
  await expect(page.getByText(/综合分[:：]\s*\d/)).toHaveCount(0)
  expect(diagnosisService.requests).toHaveLength(1)
})
