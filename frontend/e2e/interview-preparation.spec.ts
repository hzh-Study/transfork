import { createServer, type Server } from 'node:http'
import { expect, test, type Page } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT } from './helpers'

// 工单 08：面试准备用户旅程（真后端 + 可控 OpenAI 兼容服务）。
// 覆盖：配置/输入选择 → 预览（实际资料、身份过滤、接收服务、最终文本）→
// mock 模型生成 → 查看/编辑题目 → 单题重生成与版本选择 → 编辑历史恢复 →
// 状态设置 → 导出/复制；失败/重试按 V1 task-retry 先例。
// mock-api 不模拟面试外发旅程，相关用例显式 skip 并显示原因（不静默降级）。

test.describe.configure({ timeout: FILE_WALL_TIMEOUT })
// 复制全文走 navigator.clipboard：显式授予剪贴板权限，避免宿主差异导致误报
test.use({ permissions: ['clipboard-read', 'clipboard-write'] })

type CapturedRequest = {
  authorization: string | undefined
  body: Record<string, unknown>
}

type InterviewService = {
  baseUrl: string
  requests: CapturedRequest[]
  setFailNext: (value: boolean) => void
}

const INTERVIEW_CONTENT = JSON.stringify({
  questions: [
    {
      category: 'resume_followup',
      question: '请介绍你在星河科技负责的核心服务开发工作。',
      star_points: ['任务：负责服务开发', '行动：设计并实现核心接口', '结果：服务按期上线'],
      reference_answer: '我在星河科技负责服务开发，按期完成核心接口交付。',
      needs_more_info: false,
    },
    {
      category: 'behavioral',
      question: '请分享一次你解决复杂技术难题的经历。',
      star_points: ['任务：定位线上不稳定问题', '行动：梳理链路并补充监控', '结果：故障率下降'],
      reference_answer: '我曾定位一次线上不稳定问题，通过链路梳理与监控补充解决了它。',
      needs_more_info: true,
    },
    {
      category: 'professional',
      question: 'FastAPI 的依赖注入在实际项目中如何使用？',
      star_points: ['概念：Depends 组合依赖', '实践：共享校验与会话'],
      reference_answer: 'FastAPI 通过 Depends 组合可复用的依赖函数。',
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
  advice: '面试前请按 STAR 结构完整演练每道题，并核对简历中的时间线与数字。',
})

const interviewFixture = test.extend<{ interviewService: InterviewService }>({
  interviewService: async ({}, use) => {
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
        // 非流式请求（如连通性测试）按 OpenAI 契约回普通 JSON；流式任务才回 SSE
        if (!body.stream) {
          response.setHeader('Content-Type', 'application/json')
          response.end(
            JSON.stringify({
              id: 'chatcmpl-interview-nonstream',
              object: 'chat.completion',
              created: 1,
              model: 'controlled-interview-model',
              choices: [{ index: 0, message: { role: 'assistant', content: 'OK', finish_reason: 'stop' } }],
            }),
          )
          return
        }
        response.setHeader('Content-Type', 'text/event-stream')
        response.setHeader('Cache-Control', 'no-cache')
        const step = Math.max(1, Math.floor(INTERVIEW_CONTENT.length / 6))
        for (let index = 0; index < INTERVIEW_CONTENT.length; index += step) {
          const chunk = JSON.stringify({ choices: [{ delta: { content: INTERVIEW_CONTENT.slice(index, index + step) } }] })
          response.write(`data: ${chunk}\n\n`)
        }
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
      setFailNext: (value: boolean) => {
        failNext = value
      },
    })
    await new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())))
  },
})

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

async function clearAll(page: Page) {
  await page.goto('/')
  await page.evaluate(async () => {
    try {
      await fetch('/api/clear-all', { method: 'DELETE' })
    } catch {
      /* 无后端时忽略 */
    }
  })
}

async function seedConfig(page: Page, baseUrl: string) {
  const configName = `面试准备测试配置-${Date.now()}`
  await page.goto('/settings/models')
  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(configName)
  await page.getByLabel('Base URL').fill(baseUrl)
  await page.getByLabel('API Key').fill('sk-interview-test-secret')
  await page.getByLabel('模型名称').fill('controlled-interview-model')
  await page.getByRole('button', { name: '保存配置' }).click()
  const config = page.getByRole('article', { name: configName })
  await expect(config).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  const selectButton = config.getByRole('button', { name: '设为当前配置' })
  if ((await selectButton.count()) > 0) await selectButton.click()
  await expect(config.getByText('当前配置')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  // 工单 11 AC5：新 AI 任务要求连通性测试成功——种子配置必须先测通
  await config.getByRole('button', { name: '测试连接' }).click()
  await page.getByRole('dialog', { name: '连接测试说明' }).getByRole('button', { name: '确认并测试' }).click()
  await expect(page.getByRole('status')).toContainText('连接成功', { timeout: NETWORK_ASSERT_TIMEOUT })
}

async function seedResume(page: Page, versionName: string) {
  // API 播种简历，避免录入页 store.load 回写草稿竞态（targeted-optimization.spec 同款）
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
  await expect(page.getByRole('button', { name: '全文诊断' })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
}

async function seedIdentityEntryAndTarget(page: Page) {
  await page.evaluate(async () => {
    await fetch('/api/identity-fields', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'phone', value: '13911112222' }),
    })
    await fetch('/api/career-profile/entries', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        entry_type: 'work_experience',
        title: '已核实的服务开发经历',
        body: '负责服务开发与稳定性建设',
        status: 'verified',
      }),
    })
    const versions = (await (await fetch('/api/resume-versions')).json()) as {
      versions: Array<{ id: number; is_selected: boolean }>
    }
    const selected = versions.versions.find((item) => item.is_selected)
    if (selected) {
      await fetch(`/api/resume-versions/${selected.id}/job-targets`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          jd: '高级前端工程师\n\n负责团队核心页面开发。',
          position_name: '高级前端工程师',
          company: '示例科技',
        }),
      })
    }
  })
}

interviewFixture('面试准备完整旅程：预览过滤、生成、编辑、单题重生成与导出', async ({ page, interviewService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟面试准备外发旅程，需要真实后端')

  await clearAll(page)
  await seedConfig(page, interviewService.baseUrl)
  interviewService.requests.length = 0 // 连通性探测不计入业务外发断言
  await seedResume(page, '面试准备测试简历')
  await seedIdentityEntryAndTarget(page)

  await page.goto('/interview')
  await expect(page.getByRole('heading', { name: '面试准备', level: 1 })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByText('未识别内容默认不发送')).toBeVisible()

  await page.getByTestId('start-interview-button').click()
  const preview = page.getByRole('dialog', { name: '确认面试准备' })
  await expect(preview).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  // AC4：预览展示接收服务（名称/Base URL/模型）与最终文本
  await expect(preview.getByTestId('interview-service')).toContainText('Base URL：http://127.0.0.1', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(preview.getByTestId('interview-service')).toContainText('controlled-interview-model')
  await expect(preview.getByTestId('interview-final-text')).toContainText('星河科技', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // AC4：身份信息默认过滤，按次逐字段放行（补充上下文携带号码）
  await preview.getByTestId('interview-supplementary').fill('联系电话 13911112222，请优先联系')
  await preview.getByTestId('interview-refresh-preview').click()
  await expect(preview.getByTestId('interview-identity-report')).toContainText('过滤 1 个字段', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(preview.getByTestId('interview-identity-report')).toContainText('已过滤')
  await expect(preview.getByTestId('interview-final-text')).toContainText('[已过滤身份信息]', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(preview.getByTestId('interview-final-text')).not.toContainText('13911112222')
  // 逐字段放行后号码进入最终文本（el-checkbox 的 data-testid 落在外层 label，点 label 切换）
  await preview.getByTestId('interview-identity-field').click()
  await expect(preview.getByTestId('interview-identity-field')).toHaveClass(/is-checked/)
  await expect(preview.getByTestId('interview-identity-report')).toContainText('放行 1 个字段', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(preview.getByTestId('interview-final-text')).toContainText('13911112222', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // AC2：未识别内容默认不发送（其中的邮箱行也一并排除），勾选后进入最终输入
  await expect(preview.getByTestId('interview-final-text')).not.toContainText('保留的未识别片段')
  await expect(preview.getByTestId('interview-final-text')).not.toContainText('zhangsan@example.com')
  await preview.getByTestId('interview-include-unrecognized').click()
  await expect(preview.getByTestId('interview-include-unrecognized')).toHaveClass(/is-checked/)
  await expect(preview.getByTestId('interview-final-text')).toContainText('保留的未识别片段', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // AC1：类别/数量/岗位目标/已核实档案条目可选
  await expect(preview.getByTestId('interview-category-resume_followup')).toBeVisible()
  await expect(preview.getByTestId('interview-question-count')).toBeVisible()
  await preview.getByTestId('interview-job-target').selectOption({ label: '高级前端工程师（示例科技）' })
  await preview.getByTestId('interview-career-entry').click()
  await expect(preview.getByTestId('interview-career-entry')).toHaveClass(/is-checked/)
  await expect(preview.getByTestId('interview-final-text')).toContainText('已核实的服务开发经历', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  await preview.getByRole('button', { name: '确认并发送' }).click()
  await expect(page.getByText('面试准备记录已保存', { exact: true })).toBeVisible({
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // 实际外发：系统提示 + 与预览一致的最终文本；号码已按次放行
  expect(interviewService.requests).toHaveLength(1)
  expect(interviewService.requests[0]?.authorization).toBe('Bearer sk-interview-test-secret')
  const requestBody = JSON.stringify(interviewService.requests[0]?.body)
  expect(requestBody).toContain('星河科技')
  expect(requestBody).toContain('已核实的服务开发经历')
  expect(requestBody).toContain('13911112222')
  // 未识别内容已按次勾选发送（含其中的邮箱行）——默认不发送的断言在预览侧完成
  const messages = (
    interviewService.requests[0]?.body as { messages?: Array<{ role: string; content: string }> }
  )?.messages
  expect(String(messages?.[0]?.content ?? '')).toContain('面试')
  expect(String(messages?.[1]?.content ?? '')).toContain('联系电话 13911112222')

  const successDialog = page.getByRole('dialog', { name: '确认面试准备' })
  await successDialog.getByTestId('interview-open-after-success').click()
  const detail = page.locator('section[aria-label="面试准备记录详情"]')
  await expect(detail).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

  // AC3：四类题目 + STAR 要点 + 参考回答 + 待补充占位 + 准备建议
  await expect(page.getByTestId('interview-question-item')).toHaveCount(4)
  await expect(page.getByTestId('interview-question-text').first()).toContainText('星河科技')
  await expect(page.getByTestId('interview-needs-more')).toBeVisible()
  await expect(page.getByTestId('interview-advice-text')).toContainText('STAR 结构')

  // AC7：状态设置（生成中/待整理/已准备）
  await page.getByTestId('interview-status-select').selectOption('ready')
  await expect(page.getByTestId('interview-status-select')).toHaveValue('ready', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByRole('status')).toContainText('已准备', { timeout: NETWORK_ASSERT_TIMEOUT })

  // AC7/AC8：编辑题目生成新版本，原始模型结果保留
  const firstQuestion = page.getByTestId('interview-question-item').first()
  await firstQuestion.getByTestId('interview-question-edit').click()
  const editDialog = page.getByRole('dialog', { name: '编辑题目' })
  await expect(editDialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await editDialog.getByTestId('interview-edit-answer').fill('我按自己的表达重写了参考回答。')
  await editDialog.getByTestId('interview-edit-save').click()
  await expect(editDialog).toBeHidden({ timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('interview-question-answer').first()).toContainText('我按自己的表达重写了参考回答', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // AC6：单题重生成产生新候选，不覆盖用户编辑；显式选择后生效
  await page.getByTestId('interview-question-regen').first().click()
  await expect(page.getByRole('status')).toContainText('题目新候选已生成', { timeout: NETWORK_ASSERT_TIMEOUT })
  const versionSelect = page.getByTestId('interview-version-select').first()
  await expect(versionSelect.locator('option')).toHaveCount(3, { timeout: NETWORK_ASSERT_TIMEOUT })
  const options = await versionSelect.locator('option').allTextContents()
  expect(options.filter((text) => text.includes('模型生成'))).toHaveLength(2)
  expect(options.filter((text) => text.includes('用户编辑'))).toHaveLength(1)
  // 当前版本仍是用户编辑（新候选不覆盖）
  const currentOption = await versionSelect.locator('option:checked').textContent()
  expect(currentOption).toContain('用户编辑')
  await expect(page.getByTestId('interview-question-answer').first()).toContainText('我按自己的表达重写了参考回答', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // 选择新模型候选 → 参考回答切换为模型原始输出
  const modelOption = await versionSelect
    .locator('option')
    .filter({ hasText: '模型生成' })
    .nth(1)
    .getAttribute('value')
  await versionSelect.selectOption(modelOption ?? '')
  await expect(page.getByTestId('interview-question-answer').first()).toContainText(
    '我在星河科技负责服务开发，按期完成核心接口交付。',
    { timeout: NETWORK_ASSERT_TIMEOUT },
  )

  // AC7：编辑历史可查看并恢复（恢复「选择版本」→ 回到用户编辑版本）
  await page.getByTestId('interview-history-button').click()
  const historyDialog = page.getByRole('dialog', { name: '编辑历史' })
  await expect(historyDialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  // 历史：编辑题目 + 选择版本（单题重生成是模型候选，不产生用户历史）；
  // 列表按时间倒序展示，首条为「选择版本」——恢复它回到用户编辑版本
  await expect(historyDialog.getByTestId('interview-history-item')).toHaveCount(2)
  const restoreButtons = historyDialog.getByTestId(/^interview-history-restore-/)
  await restoreButtons.first().click()
  await expect(page.getByRole('status')).toContainText('历史状态已恢复', { timeout: NETWORK_ASSERT_TIMEOUT })
  await historyDialog.getByTestId('interview-history-close').click()
  await expect(page.getByTestId('interview-question-answer').first()).toContainText('我按自己的表达重写了参考回答', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })

  // AC9：复制 + 导出（格式可选，只含选定内容）
  await page.getByTestId('interview-export-button').click()
  const exportDialog = page.getByRole('dialog', { name: '导出面试手册' })
  await expect(exportDialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await page.getByTestId('interview-copy-handbook').click()
  await expect(page.getByRole('status')).toContainText('已复制', { timeout: NETWORK_ASSERT_TIMEOUT })
  await exportDialog.getByTestId('interview-export-format').selectOption('txt')
  const downloadPromise = page.waitForEvent('download', { timeout: NETWORK_ASSERT_TIMEOUT })
  await exportDialog.getByTestId('interview-export-confirm').click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toContain('.txt')
  await expect(page.getByRole('status')).toContainText('已导出', { timeout: NETWORK_ASSERT_TIMEOUT })

  // 记录列表展示独立记录
  await page.getByTestId('interview-record-delete').click()
  await page.getByTestId('interview-record-delete-cancel').click()
  await page.getByRole('button', { name: '返回列表' }).click()
  await expect(page.getByTestId('interview-record-item')).toHaveCount(1, { timeout: NETWORK_ASSERT_TIMEOUT })
})

interviewFixture('面试准备失败不保存记录且可主动重试重放固定快照', async ({ page, interviewService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟面试准备外发旅程，需要真实后端')

  await clearAll(page)
  // 先种子配置（连通性测试须在 mock 可用时完成），再打开失败开关（工单 11 AC5）
  await seedConfig(page, interviewService.baseUrl)
  interviewService.requests.length = 0 // 连通性探测不计入业务外发断言
  interviewService.setFailNext(true)
  await seedResume(page, '面试失败重试简历')

  await page.goto('/interview')
  await page.getByTestId('start-interview-button').click()
  const preview = page.getByRole('dialog', { name: '确认面试准备' })
  await expect(preview).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
  await preview.getByRole('button', { name: '确认并发送' }).click()

  // AC11：失败 → 不保存记录、错误可见、不自动重发
  await expect(page.getByTestId('interview-task-error')).toContainText('模型服务错误', {
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  await expect(page.getByTestId('interview-record-item')).toHaveCount(0, { timeout: NETWORK_ASSERT_TIMEOUT })
  expect(interviewService.requests).toHaveLength(1)

  // 用户主动重试：固定快照与参数重放
  await page.getByTestId('interview-retry').click()
  await expect(preview).toContainText('重试重放固定快照与参数', { timeout: NETWORK_ASSERT_TIMEOUT })
  await page.getByTestId('interview-confirm-retry').click()
  await expect(page.getByText('面试准备记录已保存', { exact: true })).toBeVisible({
    timeout: NETWORK_ASSERT_TIMEOUT,
  })
  // 成功后自动打开记录详情；返回列表才能看到记录条目
  await page.getByTestId('interview-close-success').click()
  await page.getByRole('button', { name: '返回列表' }).click()
  await expect(page.getByTestId('interview-record-item')).toHaveCount(1, { timeout: NETWORK_ASSERT_TIMEOUT })
  expect(interviewService.requests.length).toBeGreaterThanOrEqual(2)
  const firstFinal = String(
    (interviewService.requests[0]?.body as { messages?: Array<{ content: string }> })?.messages?.[1]?.content ?? '',
  )
  const secondFinal = String(
    (interviewService.requests[1]?.body as { messages?: Array<{ content: string }> })?.messages?.[1]?.content ?? '',
  )
  expect(firstFinal).toBe(secondFinal)
})
