import { createServer, type Server } from 'node:http'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'
import { expect, test, type Page } from '@playwright/test'

// V1 工单 04：确认 AI 优化建议的用户旅程（真实 FastAPI/MySQL + 可控模型服务）。
// mock-api 不模拟建议确认与修改历史语义，按约定显式 skip，不静默降低断言。
// 断言覆盖：模型实际发送内容、用户可见原文/建议/差异、接受/拒绝/编辑/合并、
// 批量预览确认一次写入一条修改历史、冲突阻断、保存失败与未保存草稿的未完成状态。

const MOCK_SKIP = 'mock-api 不模拟建议确认旅程，需要真实后端'

const RAW_RESUME = [
  '## 工作经历',
  '',
  '星河科技｜工程师',
  '- 负责服务开发',
  '',
  '## 项目经历',
  '',
  '数据平台项目',
  '- 负责数据管道',
].join('\n')

const MODEL_OUTPUT_A = '星河科技｜高级工程师\n• 负责服务开发与稳定性建设'
const MODEL_OUTPUT_B = '星河科技｜技术专家\n• 主导架构设计与容量规划'

type ControlledModel = {
  baseUrl: string
  requestCount: () => number
  lastRequestContent: () => string
}

/** 可控模型服务：非流式返回优化结果；按请求次序交替内容（合并旅程需要两条不同建议）。 */
const controlledModelTest = test.extend<{ controlledModel: ControlledModel }>({
  controlledModel: async ({}, use) => {
    let requests = 0
    let lastContent = ''
    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk: Buffer) => chunks.push(chunk))
      request.on('end', () => {
        requests += 1
        const body = Buffer.concat(chunks).toString('utf8')
        try {
          const parsed = JSON.parse(body) as { messages?: Array<{ content?: string }> }
          lastContent = parsed.messages?.map((m) => m.content ?? '').join('\n') ?? ''
        } catch {
          lastContent = body
        }
        const content = requests % 2 === 1 ? MODEL_OUTPUT_A : MODEL_OUTPUT_B
        response.setHeader('Content-Type', 'application/json')
        response.end(
          JSON.stringify({
            id: `chatcmpl-suggestion-${requests}`,
            object: 'chat.completion',
            created: 1,
            model: 'controlled-model',
            choices: [
              { index: 0, message: { role: 'assistant', content }, finish_reason: 'stop' },
            ],
          }),
        )
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('无法启动可控 OpenAI-compatible 服务')
    await use({
      baseUrl: `http://127.0.0.1:${address.port}/v1`,
      requestCount: () => requests,
      lastRequestContent: () => lastContent,
    })
    await new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())))
  },
})

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** 清空全部数据并建立带内容的版本（产生基线修改历史）。 */
async function resetToVersion(page: Page, name: string, rawText: string) {
  await page.goto('/')
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await page.evaluate(
        async ({ name, rawText }) => {
          const controller = new AbortController()
          const timer = setTimeout(() => controller.abort(), 10000)
          try {
            const clear = await fetch('/api/clear-all', { method: 'DELETE', signal: controller.signal })
            if (!clear.ok) throw new Error(`clear-all HTTP ${clear.status}`)
            const put = await fetch('/api/resume/current', {
              method: 'PUT',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ raw_text: rawText, version_name: name }),
              signal: controller.signal,
            })
            if (!put.ok) throw new Error(`PUT /resume/current HTTP ${put.status}`)
          } finally {
            clearTimeout(timer)
          }
        },
        { name, rawText },
      )
      await page.reload()
      return
    } catch {
      if (attempt === 2) throw new Error('初始化测试简历版本失败（多次重试后仍不可用）')
      await sleep(400)
    }
  }
}

/** 注入模型配置并设为当前、完成首次外发确认（数据准备走 API，旅程本身走 UI）。 */
async function seedModelConfig(page: Page, baseUrl: string) {
  const result = await page.evaluate(async (baseUrl) => {
    const post = async (path: string, body?: unknown) =>
      fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
    const created = await post('/api/model-configs', {
      name: `建议确认配置-${Date.now()}`,
      base_url: baseUrl,
      model_name: 'controlled-model',
      api_key: 'sk-suggestion-e2e',
    })
    if (!created.ok) throw new Error(`创建模型配置 HTTP ${created.status}`)
    const config = ((await created.json()) as { config: { id: number } }).config
    const selected = await post(`/api/model-configs/${config.id}/select`)
    if (!selected.ok) throw new Error(`选择模型配置 HTTP ${selected.status}`)
    const confirmed = await post(`/api/model-configs/${config.id}/confirm-resume-outbound`)
    if (!confirmed.ok) throw new Error(`确认外发 HTTP ${confirmed.status}`)
  }, baseUrl)
  return result
}

/** 通过 UI 对指定条目发起单条优化并等待成功。 */
async function runEntryOptimization(page: Page, entryAriaLabel: string) {
  await page.goto('/')
  await page.getByRole('textbox', { name: entryAriaLabel }).click()
  const entry = page.locator('li', { has: page.getByRole('textbox', { name: entryAriaLabel }) })
  await entry.getByRole('button', { name: '优化此条经历' }).click()
  const dialog = page.getByRole('dialog', { name: '确认单条经历优化' })
  await expect(dialog).toContainText('实际发送文本预览')
  await dialog.getByRole('button', { name: '确认并发送' }).click()
  await expect(dialog).toContainText('任务状态：succeeded', { timeout: NETWORK_ASSERT_TIMEOUT })
  await dialog.getByRole('button', { name: '关闭' }).click()
}

async function openReviewDialog(page: Page) {
  await page.getByTestId('open-suggestion-review').click()
  await expect(page.getByTestId('suggestion-review-dialog')).toBeVisible()
}

async function openSuggestionReview(page: Page) {
  await page.goto('/results')
  await openReviewDialog(page)
}

async function historyCount(page: Page): Promise<number> {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      return await page.evaluate(async () => {
        const controller = new AbortController()
        const timer = setTimeout(() => controller.abort(), 5000)
        try {
          const resp = await fetch('/api/resume/current/history', { signal: controller.signal })
          if (!resp.ok) throw new Error(`history HTTP ${resp.status}`)
          return ((await resp.json()) as { history: unknown[] }).history.length
        } finally {
          clearTimeout(timer)
        }
      })
    } catch {
      if (attempt === 2) throw new Error('读取修改历史失败')
      await sleep(300)
    }
  }
  throw new Error('unreachable')
}

async function currentResume(page: Page) {
  return page.evaluate(async () => {
    const resp = await fetch('/api/resume/current')
    if (!resp.ok) throw new Error(`resume HTTP ${resp.status}`)
    return (await resp.json()) as {
      resume: {
        structureRevision: number
        sections: Array<{ type: string; entries: string[] }>
      } | null
    }
  })
}

function sectionEntries(resume: NonNullable<Awaited<ReturnType<typeof currentResume>>['resume']>, type: string) {
  return resume.sections.find((s) => s.type === type)?.entries ?? []
}

/** 建议条目容器（testid 后缀含 record_id，用前缀定位）。 */
function suggestionItem(page: Page, sectionType: string, entryIndex: number) {
  return page.locator(`[data-testid^="suggestion-item-${sectionType}-${entryIndex}-"]`)
}

controlledModelTest(
  '逐条查看原文/建议/差异并接受：写入当前版本、生成一条修改历史，且模型收到条目原文',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

    await resetToVersion(page, '建议确认旅程', RAW_RESUME)
    await seedModelConfig(page, controlledModel.baseUrl)

    await runEntryOptimization(page, '工作经历条目 1')
    // 断言模型实际发送内容包含当前条目原文（发送范围 = 该条目）
    expect(controlledModel.lastRequestContent()).toContain('星河科技｜工程师')
    expect(controlledModel.lastRequestContent()).toContain('负责服务开发')

    const before = await historyCount(page)
    await openSuggestionReview(page)

    // 用户可见：原文、建议文本与差异
    const item = suggestionItem(page, 'work_experience', 0)
    await expect(item).toContainText('星河科技｜工程师')
    await expect(item).toContainText('负责服务开发与稳定性建设')
    await expect(item.getByText('待处理')).toBeVisible()
    const diff = item.locator('[data-testid^="suggestion-diff-"]')
    await expect(diff).toContainText('- 星河科技｜工程师')
    await expect(diff).toContainText('+ 星河科技｜高级工程师')

    await item.getByRole('button', { name: '接受' }).click()
    await expect(page.getByTestId('suggestion-success')).toContainText('一条修改历史')

    const after = await historyCount(page)
    expect(after).toBe(before + 1)
    const resume = await currentResume(page)
    expect(resume.resume).not.toBeNull()
    expect(sectionEntries(resume.resume!, 'work_experience')[0]).toBe(MODEL_OUTPUT_A)
    await expect(page.getByTestId('suggestion-state-accepted').first()).toBeVisible()
  },
)

controlledModelTest(
  '全部接受：先预览全部差异并二次确认，一次批量写入只生成一条修改历史',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

    await resetToVersion(page, '批量接受旅程', RAW_RESUME)
    await seedModelConfig(page, controlledModel.baseUrl)

    await runEntryOptimization(page, '工作经历条目 1')
    await runEntryOptimization(page, '项目经历条目 1')

    const before = await historyCount(page)
    await openSuggestionReview(page)
    await expect(page.getByTestId('suggestion-unit-work_experience-0')).toBeVisible()
    await expect(page.getByTestId('suggestion-unit-project_experience-0')).toBeVisible()

    await page.getByTestId('accept-all').click()
    const preview = page.getByTestId('batch-preview')
    await expect(preview).toBeVisible()
    await expect(preview).toContainText('只生成一条修改历史')
    // 预览展示全部差异
    await expect(preview.getByTestId('batch-unit-work_experience-0')).toContainText('高级工程师')
    await expect(preview.getByTestId('batch-unit-project_experience-0')).toBeVisible()

    await page.getByTestId('batch-confirm').click()
    await expect(page.getByTestId('suggestion-success')).toContainText('一条修改历史')

    const after = await historyCount(page)
    expect(after).toBe(before + 1)
    const resume = await currentResume(page)
    expect(sectionEntries(resume.resume!, 'work_experience')[0]).toBe(MODEL_OUTPUT_A)
    expect(sectionEntries(resume.resume!, 'project_experience')[0]).toBe(MODEL_OUTPUT_B)
    await expect(page.getByTestId('suggestion-counts')).toContainText('已接受 2')
  },
)

controlledModelTest(
  '全部拒绝：只更新处理状态，不改简历也不生成修改历史',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

    await resetToVersion(page, '全部拒绝旅程', RAW_RESUME)
    await seedModelConfig(page, controlledModel.baseUrl)

    await runEntryOptimization(page, '工作经历条目 1')
    await runEntryOptimization(page, '项目经历条目 1')

    const beforeHistory = await historyCount(page)
    const beforeResume = await currentResume(page)
    await openSuggestionReview(page)

    await page.getByTestId('reject-all').click()
    const confirm = page.getByTestId('reject-all-confirm')
    await expect(confirm).toContainText('不会修改当前简历')
    await page.getByTestId('reject-all-confirm-button').click()
    await expect(page.getByTestId('suggestion-success')).toContainText('未修改简历')

    const afterHistory = await historyCount(page)
    expect(afterHistory).toBe(beforeHistory)
    const afterResume = await currentResume(page)
    expect(afterResume.resume!.structureRevision).toBe(beforeResume.resume!.structureRevision)
    expect(sectionEntries(afterResume.resume!, 'work_experience')[0]).toContain('星河科技｜工程师')
    await expect(page.getByTestId('suggestion-counts')).toContainText('已拒绝 2')
  },
)

controlledModelTest(
  '冲突阻断：条目在生成后被编辑时不能接受，界面给出下一步提示且状态保持未完成',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

    await resetToVersion(page, '冲突阻断旅程', RAW_RESUME)
    await seedModelConfig(page, controlledModel.baseUrl)
    await runEntryOptimization(page, '工作经历条目 1')

    // 生成后手动编辑目标条目（结构版本前进）
    await page.evaluate(async () => {
      const resp = await fetch('/api/resume/current')
      const { resume } = (await resp.json()) as {
        resume: { rawRevision: number; structureRevision: number; sections: Array<{ type: string; entries: string[] }> }
      }
      const sections = resume.sections.map((section) =>
        section.type === 'work_experience'
          ? { ...section, entries: ['星河科技｜工程师（生成后被手动编辑）\n• 负责别的事'] }
          : section,
      )
      const put = await fetch('/api/resume/current/structured', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sections,
          raw_revision: resume.rawRevision,
          structure_revision: resume.structureRevision,
        }),
      })
      if (!put.ok) throw new Error(`structured HTTP ${put.status}`)
    })

    await openSuggestionReview(page)
    const item = suggestionItem(page, 'work_experience', 0)
    await expect(item.getByTestId('suggestion-conflict')).toContainText('结构已变化')
    await expect(item.getByRole('button', { name: '接受' })).toBeDisabled()
    await expect(item.getByText('待处理')).toBeVisible()
    // 批量接受同样被阻止并说明下一步
    await expect(page.getByTestId('batch-hint')).toContainText('冲突')
    await expect(page.getByTestId('accept-all')).toBeDisabled()
  },
)

controlledModelTest(
  '保存失败时保留未完成状态：接受失败后建议仍为待处理，可重试',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

    await resetToVersion(page, '保存失败旅程', RAW_RESUME)
    await seedModelConfig(page, controlledModel.baseUrl)
    await runEntryOptimization(page, '工作经历条目 1')

    await page.route('**/api/suggestions/apply', (route) =>
      route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: '模拟保存失败，请稍后重试。' }),
      }),
    )

    await openSuggestionReview(page)
    const item = suggestionItem(page, 'work_experience', 0)
    await item.getByRole('button', { name: '接受' }).click()
    await expect(page.getByTestId('suggestion-error')).toContainText('模拟保存失败')
    // 未完成状态保留：仍是待处理，没有写入
    await expect(item.getByText('待处理')).toBeVisible()

    await page.unroute('**/api/suggestions/apply')
    const resume = await currentResume(page)
    expect(sectionEntries(resume.resume!, 'work_experience')[0]).toContain('星河科技｜工程师')
  },
)

controlledModelTest(
  '存在未保存草稿时阻止建议写入并提示先保存草稿',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

    await resetToVersion(page, '草稿阻止旅程', RAW_RESUME)
    await seedModelConfig(page, controlledModel.baseUrl)
    await runEntryOptimization(page, '工作经历条目 1')

    // 让结构化自动保存失败 → 产生未保存草稿
    await page.route('**/api/resume/current/structured', (route) =>
      route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: '模拟结构保存失败' }),
      }),
    )
    await page.goto('/')
    const entry = page.getByRole('textbox', { name: '工作经历条目 1' })
    await entry.fill('星河科技｜工程师（未保存的草稿）\n• 负责服务开发')
    await sleep(1200) // 250ms 防抖 + 失败保存

    // 前置条件（带证据断言）：录入页状态徽标显示「未保存」，草稿确实产生
    await expect(page.getByRole('status').filter({ hasText: '未保存' })).toBeVisible()

    // 未保存草稿是客户端（Pinia）状态：必须走 SPA 导航（真实用户的 RouterLink 路径）。
    // 整页 goto('/results') 会重建 JS 上下文并重置 store，草稿状态不会跨整页加载存活。
    await page.getByRole('link', { name: '结果记录' }).click()
    await expect(page).toHaveURL(/\/results/)
    await openReviewDialog(page)
    await expect(page.getByTestId('suggestion-draft-blocked')).toContainText('未保存')
    const item = suggestionItem(page, 'work_experience', 0)
    await expect(item.getByRole('button', { name: '接受' })).toBeDisabled()
    await expect(page.getByTestId('accept-all')).toBeDisabled()
  },
)

controlledModelTest(
  '合并同一条目上的多条建议为一次最终编辑：一次写入一条历史，参与建议各自记录状态',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

    await resetToVersion(page, '合并建议旅程', RAW_RESUME)
    await seedModelConfig(page, controlledModel.baseUrl)

    // 同一条目两次优化：模型交替返回不同建议文本
    await runEntryOptimization(page, '工作经历条目 1')
    await runEntryOptimization(page, '工作经历条目 1')
    expect(controlledModel.requestCount()).toBe(2)

    const before = await historyCount(page)
    await openSuggestionReview(page)

    const group = page.getByTestId('suggestion-unit-work_experience-0')
    await expect(group.getByText('同条目 2 条待处理建议，可合并')).toBeVisible()
    const selects = group.locator('input[type="checkbox"]')
    await expect(selects).toHaveCount(2)
    await selects.nth(0).check()
    await selects.nth(1).check()

    await page.getByTestId('merge-selected').click()
    await expect(page.getByTestId('merge-panel')).toContainText('合并 2 条建议')
    const finalText = '星河科技｜技术专家\n• 负责服务开发、架构设计与容量规划（合并后最终文本）'
    await page.getByTestId('merge-text').fill(finalText)
    await page.getByTestId('merge-confirm').click()
    await expect(page.getByTestId('suggestion-success')).toContainText('一条修改历史')

    const after = await historyCount(page)
    expect(after).toBe(before + 1)
    const resume = await currentResume(page)
    expect(sectionEntries(resume.resume!, 'work_experience')[0]).toBe(finalText)
    await expect(page.getByTestId('suggestion-counts')).toContainText('已编辑 2')
  },
)
