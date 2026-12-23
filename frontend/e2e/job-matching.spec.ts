import { createServer, type Server } from 'node:http'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'
import { expect, test, type Page } from '@playwright/test'

// V1 工单 08：岗位匹配用户旅程。
// 真实后端旅程用可控 OpenAI 兼容服务断言实际外发范围与评分记录；
// mock 模式下 matching 旅程依赖真实解析与外发确认链路，显式 skip（不静默降低断言）。

type CapturedRequest = {
  authorization: string | undefined
  body: Record<string, unknown>
}

type MatchingService = {
  baseUrl: string
  requests: CapturedRequest[]
  setInsufficient: (value: boolean) => void
}

const matchingFixture = test.extend<{ matchingService: MatchingService }>({
  matchingService: async ({}, use) => {
    const requests: CapturedRequest[] = []
    let insufficient = false

    function matching(): string {
      const dimensions = [
        {
          key: 'keyword_match',
          name: '关键词匹配',
          score: 80,
          basis: 'JD 任职要求关键词与简历条目用词的可核对对应',
          jd_evidence: ['任职要求：5 年以上经验'],
          resume_evidence: ['工作经历 · 条目 1：星河科技｜工程师'],
        },
        {
          key: 'experience_match',
          name: '经历匹配',
          score: 70,
          basis: '岗位职责与工作经历内容的可核对重合',
          jd_evidence: ['负责团队核心页面开发'],
          resume_evidence: ['工作经历 · 条目 1：负责服务开发'],
        },
        insufficient
          ? {
              key: 'skill_match',
              name: '技能匹配',
              score: null,
              basis: '发送内容中的技能信息无法与 JD 技能要求建立可核对对应。',
              jd_evidence: ['团队核心页面开发'],
              resume_evidence: [],
            }
          : {
              key: 'skill_match',
              name: '技能匹配',
              score: 90,
              basis: 'JD 所需技能与简历技能清单的可核对对应',
              jd_evidence: ['团队核心页面开发'],
              resume_evidence: ['技能清单：Python'],
            },
      ]
      const scores = dimensions.map((d) => d.score).filter((s): s is number => s !== null)
      return JSON.stringify({
        dimensions,
        overall_score: scores.length === 3 ? scores.reduce((a, b) => a + b, 0) / 3 : null,
        matched_keywords: [{ term: '服务开发', resume_evidence: '工作经历 · 条目 1' }],
        missing_keywords: ['页面开发'],
        matched_skills: [{ term: 'Python', resume_evidence: '技能清单' }],
        missing_skills: ['React'],
        missing_requirements: ['5 年以上经验'],
        disclaimer: '匹配分析是辅助判断，不预测招聘或录用结果。',
      })
    }

    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk) => chunks.push(chunk))
      request.on('end', () => {
        const body = JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown>
        requests.push({ authorization: request.headers.authorization, body })
        response.statusCode = 200
        response.setHeader('Content-Type', 'text/event-stream')
        response.setHeader('Cache-Control', 'no-cache')
        response.write(`data: ${JSON.stringify({ choices: [{ delta: { content: matching() } }] })}\n\n`)
        response.write('data: [DONE]\n\n')
        response.end()
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('无法启动可控 OpenAI-compatible 服务')

    await use({
      baseUrl: `http://127.0.0.1:${address.port}/v1`,
      requests,
      setInsufficient: (value) => {
        insufficient = value
      },
    })
    await new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())))
  },
})

async function seedConfig(page: Page, baseUrl: string) {
  const configName = `匹配测试配置-${Date.now()}`
  await page.goto('/settings/models')
  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(configName)
  await page.getByLabel('Base URL').fill(baseUrl)
  await page.getByLabel('API Key').fill('sk-matching-test-secret')
  await page.getByLabel('模型名称').fill('controlled-matching-model')
  await page.getByRole('button', { name: '保存配置' }).click()
  const config = page.getByRole('article', { name: configName })
  await expect(config).toBeVisible()
  // 真实后端新建不选中，需手动选择；mock 首个配置自动选中（按钮 v-if 隐藏），两种状态都断言为当前配置
  const selectButton = config.getByRole('button', { name: '设为当前配置' })
  if ((await selectButton.count()) > 0) await selectButton.click()
  await expect(config.getByText('当前配置')).toBeVisible()
}

const RESUME_TEXT = [
  '# 张三',
  '邮箱：zhangsan@example.com',
  '',
  '## 工作经历',
  '2022-2024 星河科技｜后端工程师',
  '• 负责服务开发',
  '',
  '## 教育经历',
  '某大学｜计算机科学',
  '',
  '## 技能清单',
  'Python、TypeScript',
  '',
  '## 未归类标题',
  '保留的未识别片段',
].join('\n')

async function seedResumeAndTarget(page: Page, versionName: string) {
  // 以 API 播种简历（job-targets.spec 同款）：UI fill 会与录入页 onMounted 的
  // store.load 回写草稿竞态（load 完成后 draft 被重置为空），本旅程焦点是匹配流程
  await page.evaluate(
    async ({ text, name }) => {
      await fetch('/api/resume/current', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ raw_text: text, version_name: name }),
      })
    },
    { text: RESUME_TEXT, name: versionName },
  )
  await page.goto('/')
  // 解析成功信号：首页出现「全文诊断」入口（仅在已保存且解析成功时渲染）
  await expect(page.getByRole('button', { name: '全文诊断' })).toBeVisible()

  // 新建岗位目标（首个目标自动选中；未选中时显式选择）
  await page.getByTestId('job-targets-button').click()
  const dialog = page.getByRole('dialog', { name: '岗位目标', exact: true })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('新建岗位目标 JD').fill('高级前端工程师\n\n负责团队核心页面开发。\n\n任职要求：\n- 5 年以上经验')
  await dialog.getByRole('button', { name: '新建岗位目标' }).click()
  const targetItem = dialog.getByRole('listitem').filter({ hasText: '高级前端工程师' }).first()
  await expect(targetItem).toBeVisible()
  const selectButton = targetItem.getByRole('button', { name: /^选择/ })
  if (await selectButton.count()) await selectButton.click()
  await expect(targetItem.getByText('已选择')).toBeVisible()
  await dialog.getByRole('button', { name: '关闭' }).click()
}

matchingFixture('用户可预览并完成岗位匹配，保存三维证据与独立匹配记录', async ({ page, matchingService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟匹配外发旅程，需要真实后端')

  await page.goto('/')
  await page.evaluate(async () => {
    try {
      await fetch('/api/clear-all', { method: 'DELETE' })
    } catch {
      /* 无后端时忽略 */
    }
  })

  await seedConfig(page, matchingService.baseUrl)
  await seedResumeAndTarget(page, '匹配测试简历')

  await page.goto('/matching')
  await expect(page.getByRole('heading', { name: '岗位匹配', level: 1 })).toBeVisible()
  await expect(page.getByText('匹配是辅助判断，不预测招聘或录用结果')).toBeVisible()
  await expect(page.getByText('已选岗位目标：高级前端工程师')).toBeVisible()

  await page.getByTestId('start-matching-button').click()
  const preview = page.getByRole('dialog', { name: '确认岗位匹配分析' })
  await expect(preview).toBeVisible()
  // 预览显示最终文本、接收服务与发送范围
  await expect(preview).toContainText('本次将发送当前结构化简历、未识别内容与所选岗位目标（高级前端工程师）')
  await expect(preview).toContainText('接收服务：http://127.0.0.1')
  await expect(preview).toContainText('实际发送文本预览')
  await expect(preview).toContainText('[已过滤身份信息]')
  await expect(preview).toContainText('保留的未识别片段')
  await expect(preview).not.toContainText('zhangsan@example.com')
  await preview.getByRole('button', { name: '确认并发送' }).click()

  await expect(page.getByText('匹配记录已保存', { exact: true })).toBeVisible()
  await expect(page.getByText('关键词匹配').last()).toBeVisible()
  await expect(page.getByText('经历匹配').last()).toBeVisible()
  await expect(page.getByText('技能匹配').last()).toBeVisible()
  await expect(page.getByText(/综合分[:：]\s*80/).last()).toBeVisible()
  await expect(page.getByLabel('匹配结果').getByText('不预测招聘或录用结果')).toBeVisible()
  // 已匹配/缺失关键词与硬技能、未匹配岗位要求
  await expect(page.getByText('服务开发 — 简历证据：工作经历 · 条目 1')).toBeVisible()
  await expect(page.getByText('React', { exact: true }).last()).toBeVisible()
  await expect(page.getByText('5 年以上经验', { exact: true }).last()).toBeVisible()

  // 断言可控服务实际收到的请求内容与范围
  expect(matchingService.requests).toHaveLength(1)
  expect(matchingService.requests[0]?.authorization).toBe('Bearer sk-matching-test-secret')
  const requestBody = JSON.stringify(matchingService.requests[0]?.body)
  expect(requestBody).toContain('星河科技')
  expect(requestBody).toContain('高级前端工程师')
  expect(requestBody).toContain('job_matching')
  expect(requestBody).not.toContain('zhangsan@example.com')
  expect(matchingService.requests[0]?.body).toMatchObject({
    model: 'controlled-matching-model',
    stream: true,
  })

  // 独立记录列表 + 按岗位目标筛选
  await expect(page.getByTestId('matching-record-item')).toHaveCount(1)
  await page.getByTestId('matching-target-filter').selectOption({ label: '高级前端工程师' })
  await expect(page.getByTestId('matching-record-item')).toHaveCount(1)
})

matchingFixture('任一维度信息不足时不计算综合分', async ({ page, matchingService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟匹配外发旅程，需要真实后端')

  await page.goto('/')
  await page.evaluate(async () => {
    try {
      await fetch('/api/clear-all', { method: 'DELETE' })
    } catch {
      /* 无后端时忽略 */
    }
  })

  matchingService.setInsufficient(true)
  await seedConfig(page, matchingService.baseUrl)
  await seedResumeAndTarget(page, '信息不足匹配简历')

  await page.goto('/matching')
  await page.getByTestId('start-matching-button').click()
  await page.getByRole('dialog', { name: '确认岗位匹配分析' }).getByRole('button', { name: '确认并发送' }).click()

  await expect(page.getByText('匹配记录已保存', { exact: true })).toBeVisible()
  await expect(page.getByText('信息不足', { exact: true }).last()).toBeVisible()
  // 结果区主标题与记录列表摘要行都含此文案，限定在匹配结果容器内断言
  await expect(page.getByLabel('匹配结果').getByText('综合分：信息不足，不计算')).toBeVisible()
  await expect(page.getByText(/综合分[:：]\s*\d/)).toHaveCount(0)
  // 信息不足 ≠ 未匹配：缺失岗位要求仍列出
  await expect(page.getByText('未匹配的岗位要求')).toBeVisible()
  expect(matchingService.requests).toHaveLength(1)
})

matchingFixture('匹配失败不保存记录且可重试绑定原版本与目标', async ({ page, matchingService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟匹配外发旅程，需要真实后端')

  await page.goto('/')
  await page.evaluate(async () => {
    try {
      await fetch('/api/clear-all', { method: 'DELETE' })
    } catch {
      /* 无后端时忽略 */
    }
  })

  // 首次请求返回 500，重试后成功
  let failNext = true
  const server: Server = createServer((request, response) => {
    const chunks: Buffer[] = []
    request.on('data', (chunk) => chunks.push(chunk))
    request.on('end', () => {
      matchingService.requests.push({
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
      response.setHeader('Content-Type', 'text/event-stream')
      const content = JSON.stringify({
        dimensions: [
          { key: 'keyword_match', name: '关键词匹配', score: 80, basis: '可核对对应', jd_evidence: ['任职要求'], resume_evidence: ['工作经历 · 条目 1'] },
          { key: 'experience_match', name: '经历匹配', score: 70, basis: '可核对重合', jd_evidence: ['岗位职责'], resume_evidence: ['工作经历 · 条目 1'] },
          { key: 'skill_match', name: '技能匹配', score: 90, basis: '可核对对应', jd_evidence: ['技能要求'], resume_evidence: ['技能清单'] },
        ],
        overall_score: 80,
        matched_keywords: [{ term: '服务开发', resume_evidence: '工作经历 · 条目 1' }],
        missing_keywords: ['页面开发'],
        matched_skills: [{ term: 'Python', resume_evidence: '技能清单' }],
        missing_skills: ['React'],
        missing_requirements: ['5 年以上经验'],
        disclaimer: '匹配分析是辅助判断，不预测招聘或录用结果。',
      })
      response.write(`data: ${JSON.stringify({ choices: [{ delta: { content } }] })}\n\n`)
      response.write('data: [DONE]\n\n')
      response.end()
    })
  })
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('无法启动可控服务')
  const baseUrl = `http://127.0.0.1:${address.port}/v1`

  try {
    await seedConfig(page, baseUrl)
    await seedResumeAndTarget(page, '失败重试匹配简历')

    await page.goto('/matching')
    await page.getByTestId('start-matching-button').click()
    await page.getByRole('dialog', { name: '确认岗位匹配分析' }).getByRole('button', { name: '确认并发送' }).click()

    // 失败：不保存记录（页面告警与对话框内状态同文案，限定在对话框内断言）
    const failDialog = page.getByRole('dialog', { name: '确认岗位匹配分析' })
    await expect(failDialog.getByText('模型服务错误')).toBeVisible()
    await expect(page.getByTestId('matching-record-item')).toHaveCount(0)

    // 用户主动重试 → 成功 → 保存记录
    await page.getByRole('button', { name: '重试' }).click()
    const retryDialog = page.getByRole('dialog', { name: '确认岗位匹配分析' })
    await expect(retryDialog).toContainText('重试继续绑定原简历版本与岗位目标')
    await retryDialog.getByRole('button', { name: '确认重试' }).click()
    await expect(page.getByText('匹配记录已保存', { exact: true })).toBeVisible()
    await expect(page.getByTestId('matching-record-item')).toHaveCount(1)
    expect(matchingService.requests.length).toBeGreaterThanOrEqual(2)
  } finally {
    await new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())))
  }
})

matchingFixture('岗位目标编辑后旧匹配记录标记基于旧目标且快照不变', async ({ page, matchingService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟匹配外发旅程，需要真实后端')

  await page.goto('/')
  await page.evaluate(async () => {
    try {
      await fetch('/api/clear-all', { method: 'DELETE' })
    } catch {
      /* 无后端时忽略 */
    }
  })

  await seedConfig(page, matchingService.baseUrl)
  await seedResumeAndTarget(page, '目标编辑匹配简历')

  await page.goto('/matching')
  await page.getByTestId('start-matching-button').click()
  await page.getByRole('dialog', { name: '确认岗位匹配分析' }).getByRole('button', { name: '确认并发送' }).click()
  await expect(page.getByText('匹配记录已保存', { exact: true })).toBeVisible()

  // 成功后确认对话框按设计保持打开，需显式关闭再操作页面（否则遮挡导航按钮）
  const successDialog = page.getByRole('dialog', { name: '确认岗位匹配分析' })
  await successDialog.getByRole('button', { name: '关闭' }).click()
  await expect(successDialog).toBeHidden()

  // 编辑岗位目标 JD → 旧记录标记基于旧目标，创建时快照保留
  await page.getByTestId('job-targets-button').click()
  const dialog = page.getByRole('dialog', { name: '岗位目标', exact: true })
  const targetItem = dialog.getByRole('listitem').filter({ hasText: '高级前端工程师' }).first()
  await targetItem.getByRole('button', { name: /^编辑/ }).click()
  const saveResponse = page.waitForResponse(
    (response) => response.url().includes('/api/job-targets/') && response.request().method() === 'PUT',
  )
  await targetItem.getByLabel('JD').fill('资深前端工程师\n改写后的 JD')
  await saveResponse
  await expect(targetItem.getByText('已保存')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await dialog.getByRole('button', { name: '关闭' }).click()

  await page.goto('/matching')
  await expect(page.getByTestId('matching-record-stale')).toContainText('基于旧目标')
  await expect(page.getByTestId('matching-record-stale')).not.toContainText('基于旧内容')
})

matchingFixture('未选择岗位目标时不能发起匹配分析', async ({ page, matchingService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟匹配外发旅程，需要真实后端')

  await page.goto('/')
  await page.evaluate(async () => {
    try {
      await fetch('/api/clear-all', { method: 'DELETE' })
    } catch {
      /* 无后端时忽略 */
    }
  })

  await seedConfig(page, matchingService.baseUrl)
  await seedResumeAndTarget(page, '未选目标匹配简历')

  // 取消已选目标
  await page.getByTestId('job-targets-button').click()
  const dialog = page.getByRole('dialog', { name: '岗位目标', exact: true })
  const targetItem = dialog.getByRole('listitem').filter({ hasText: '高级前端工程师' }).first()
  await targetItem.getByRole('button', { name: /^取消选择/ }).click()
  await dialog.getByRole('button', { name: '关闭' }).click()

  await page.goto('/matching')
  await expect(page.getByTestId('start-matching-button')).toBeDisabled()
  await expect(page.getByText('请先在「岗位目标」中选择一个已保存岗位目标。')).toBeVisible()
  expect(matchingService.requests).toHaveLength(0)
})

test('mock 模式：完成匹配旅程并按岗位目标筛选记录', async ({ page }) => {
  test.skip(process.env.MOCK_API !== '1', '该旅程依赖 mock-api 的匹配任务模拟')

  await page.goto('/')
  await page.evaluate(async () => {
    try {
      await fetch('/api/clear-all', { method: 'DELETE' })
    } catch {
      /* 忽略 */
    }
  })

  await seedConfig(page, 'http://127.0.0.1:9/v1')
  await seedResumeAndTarget(page, 'mock 匹配简历')

  await page.goto('/matching')
  await expect(page.getByRole('heading', { name: '岗位匹配', level: 1 })).toBeVisible()
  await expect(page.getByText('已选岗位目标：高级前端工程师')).toBeVisible()
  await page.getByTestId('start-matching-button').click()
  const preview = page.getByRole('dialog', { name: '确认岗位匹配分析' })
  await expect(preview).toContainText('实际发送文本预览')
  await expect(preview).toContainText('接收服务：http://127.0.0.1:9/v1')
  await preview.getByRole('button', { name: '确认并发送' }).click()

  await expect(page.getByText('匹配记录已保存', { exact: true })).toBeVisible()
  await expect(page.getByText('关键词匹配').last()).toBeVisible()
  await expect(page.getByText('技能匹配').last()).toBeVisible()
  await expect(page.getByText(/综合分[:：]\s*80/).last()).toBeVisible()
  await expect(page.getByLabel('匹配结果').getByText('不预测招聘或录用结果')).toBeVisible()

  // 独立记录列表 + 按岗位目标筛选
  await expect(page.getByTestId('matching-record-item')).toHaveCount(1)
  await page.getByTestId('matching-target-filter').selectOption({ label: '高级前端工程师' })
  await expect(page.getByTestId('matching-record-item')).toHaveCount(1)
  await page.getByTestId('matching-target-filter').selectOption({ label: '全部岗位目标' })
  await expect(page.getByTestId('matching-record-item')).toHaveCount(1)
})
