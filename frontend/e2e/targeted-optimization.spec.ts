import { createServer, type Server } from 'node:http'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'
import { expect, test, type Page } from '@playwright/test'

// V1 工单 10：岗位定向优化用户旅程。
// 真实后端旅程用可控 OpenAI 兼容服务断言实际外发范围、类别/强度系统提示与独立记录；
// 建议逐条确认写回走 04 的确认面；mock 模式仅覆盖发起→预览→记录→筛选的模拟旅程，
// 需要真实解析/外发确认/建议写回的旅程显式 skip（不静默降低断言）。

type CapturedRequest = {
  authorization: string | undefined
  body: Record<string, unknown>
}

type TargetedService = {
  baseUrl: string
  requests: CapturedRequest[]
  setFailNext: (value: boolean) => void
}

const TARGETED_CONTENT = JSON.stringify({
  resume_text: [
    '# 张三',
    '邮箱：zhangsan@example.com',
    '',
    '## 工作经历',
    '2022-2024 星河科技｜后端工程师',
    '• 负责服务开发，覆盖团队核心页面方向',
    '',
    '## 教育经历',
    '某大学｜计算机科学',
    '',
    '## 技能清单',
    'Python、TypeScript',
    '',
    '## 未归类标题',
    '保留的未识别片段',
  ].join('\n'),
  missing_keywords: ['页面开发'],
  missing_skills: ['React'],
})

const targetedFixture = test.extend<{ targetedService: TargetedService }>({
  targetedService: async ({}, use) => {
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
        response.setHeader('Content-Type', 'text/event-stream')
        response.setHeader('Cache-Control', 'no-cache')
        const step = Math.max(1, Math.floor(TARGETED_CONTENT.length / 4))
        for (let index = 0; index < TARGETED_CONTENT.length; index += step) {
          const chunk = JSON.stringify({ choices: [{ delta: { content: TARGETED_CONTENT.slice(index, index + step) } }] })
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

async function seedConfig(page: Page, baseUrl: string) {
  const configName = `定向优化测试配置-${Date.now()}`
  await page.goto('/settings/models')
  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(configName)
  await page.getByLabel('Base URL').fill(baseUrl)
  await page.getByLabel('API Key').fill('sk-targeted-test-secret')
  await page.getByLabel('模型名称').fill('controlled-targeted-model')
  await page.getByRole('button', { name: '保存配置' }).click()
  const config = page.getByRole('article', { name: configName })
  await expect(config).toBeVisible()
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
  // 以 API 播种简历（job-matching.spec 同款）：UI fill 会与录入页 onMounted 的
  // store.load 回写草稿竞态，本旅程焦点是定向优化流程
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
  await expect(page.getByRole('button', { name: '全文诊断' })).toBeVisible()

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

targetedFixture('用户可预览并完成岗位定向优化，缺失关键词只作建议且记录按目标独立', async ({ page, targetedService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟定向优化外发旅程，需要真实后端')

  await clearAll(page)
  await seedConfig(page, targetedService.baseUrl)
  await seedResumeAndTarget(page, '定向优化测试简历')

  await page.goto('/targeted-optimization')
  await expect(page.getByRole('heading', { name: '岗位定向优化', level: 1 })).toBeVisible()
  await expect(page.getByText('无需先做匹配')).toBeVisible()
  await expect(page.getByText('已选岗位目标：高级前端工程师')).toBeVisible()

  await page.getByTestId('start-targeted-button').click()
  const preview = page.getByRole('dialog', { name: '确认岗位定向优化' })
  await expect(preview).toBeVisible()
  // 预览显示最终发送内容、接收服务与发送范围（服务端最终外发快照）
  await expect(preview).toContainText('本次将发送当前结构化简历、未识别内容与所选岗位目标（高级前端工程师）')
  await expect(preview).toContainText('接收服务：http://127.0.0.1')
  await expect(preview).toContainText('实际发送文本预览')
  await expect(preview).toContainText('[已过滤身份信息]')
  await expect(preview).toContainText('保留的未识别片段')
  await expect(preview).not.toContainText('zhangsan@example.com')
  // 类别/强度可单次覆盖（默认版本类别与中度）
  // Element Plus 将下拉面板传送到 body，选项按 page 级定位（role-rules-strength.spec 同款）
  await expect(preview.getByTestId('targeted-category')).toBeVisible()
  await expect(preview.getByTestId('targeted-strength')).toBeVisible()
  await preview.getByTestId('targeted-category').click()
  await page.getByRole('option', { name: '前端开发', exact: true }).click()
  await preview.getByTestId('targeted-strength').click()
  await page.getByRole('option', { name: '深度', exact: true }).click()
  await preview.getByRole('button', { name: '确认并发送' }).click()

  await expect(page.getByText('岗位定向优化记录已保存', { exact: true })).toBeVisible()
  // 缺失关键词只作建议展示，不直接写入
  await expect(page.getByTestId('targeted-missing-keyword')).toHaveText(['页面开发'])
  await expect(page.getByText('仅作建议，需核实后经确认流程写入')).toBeVisible()
  await expect(page.getByText('只有接受或编辑后的内容才会写入当前简历版本')).toBeVisible()
  // 成功对话框明确不提供一键套用（产品文案：不自动覆盖 + 必须逐条确认后才写入）
  const successDialog = page.getByRole('dialog', { name: '确认岗位定向优化' })
  await expect(successDialog).toContainText('当前简历不会被自动覆盖')
  await expect(successDialog).toContainText('逐条接受、编辑或拒绝后才会写入')

  // 断言可控服务实际收到的请求内容与范围
  expect(targetedService.requests).toHaveLength(1)
  expect(targetedService.requests[0]?.authorization).toBe('Bearer sk-targeted-test-secret')
  const requestBody = JSON.stringify(targetedService.requests[0]?.body)
  expect(requestBody).toContain('星河科技')
  expect(requestBody).toContain('高级前端工程师')
  expect(requestBody).toContain('targeted_optimization')
  expect(requestBody).not.toContain('zhangsan@example.com')
  const systemContent = String(
    (targetedService.requests[0]?.body as { messages?: Array<{ role: string; content: string }> })?.messages?.[0]
      ?.content ?? '',
  )
  expect(systemContent).toContain('前端开发')
  expect(systemContent).toContain('深度')
  expect(systemContent).toContain('岗位定向优化')

  // 独立记录列表 + 按岗位目标筛选；不与匹配记录耦合
  await expect(page.getByTestId('targeted-record-item')).toHaveCount(1)
  await page.getByTestId('targeted-target-filter').selectOption({ label: '高级前端工程师' })
  await expect(page.getByTestId('targeted-record-item')).toHaveCount(1)
})

targetedFixture('定向优化失败不保存记录且可重试绑定原版本与目标', async ({ page, targetedService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟定向优化外发旅程，需要真实后端')

  await clearAll(page)
  targetedService.setFailNext(true)
  await seedConfig(page, targetedService.baseUrl)
  await seedResumeAndTarget(page, '失败重试定向优化简历')

  await page.goto('/targeted-optimization')
  await page.getByTestId('start-targeted-button').click()
  await page.getByRole('dialog', { name: '确认岗位定向优化' }).getByRole('button', { name: '确认并发送' }).click()

  const failDialog = page.getByRole('dialog', { name: '确认岗位定向优化' })
  await expect(failDialog.getByText('模型服务错误')).toBeVisible()
  await expect(page.getByTestId('targeted-record-item')).toHaveCount(0)

  await page.getByRole('button', { name: '重试' }).click()
  const retryDialog = page.getByRole('dialog', { name: '确认岗位定向优化' })
  await expect(retryDialog).toContainText('重试继续绑定原简历版本、岗位目标与类别/强度参数')
  await retryDialog.getByRole('button', { name: '确认重试' }).click()
  await expect(page.getByText('岗位定向优化记录已保存', { exact: true })).toBeVisible()
  await expect(page.getByTestId('targeted-record-item')).toHaveCount(1)
  expect(targetedService.requests.length).toBeGreaterThanOrEqual(2)
})

targetedFixture('定向优化建议经逐条确认后才写入并生成修改历史', async ({ page, targetedService }) => {
  test.skip(process.env.MOCK_API === '1', '建议逐条写回需要真实后端，mock-api 不模拟')

  await clearAll(page)
  await seedConfig(page, targetedService.baseUrl)
  await seedResumeAndTarget(page, '建议确认定向优化简历')

  await page.goto('/targeted-optimization')
  await page.getByTestId('start-targeted-button').click()
  await page.getByRole('dialog', { name: '确认岗位定向优化' }).getByRole('button', { name: '确认并发送' }).click()
  await expect(page.getByText('岗位定向优化记录已保存', { exact: true })).toBeVisible()
  // 成功结果区（含建议确认入口）在对话框打开期间即渲染
  await expect(page.locator('section[aria-label="定向优化结果"]')).toBeVisible()
  await expect(page.getByTestId('open-suggestion-review')).toBeVisible()
  const successDialog = page.getByRole('dialog', { name: '确认岗位定向优化' })
  await successDialog.getByRole('button', { name: '关闭' }).click()
  await expect(successDialog).toBeHidden()
  // 关闭对话框后结果区与建议确认入口保留（不清空成功任务态）
  await expect(page.getByTestId('open-suggestion-review')).toBeVisible()

  // 当前简历未被直接改写（写入前结构版本不变）
  const beforeText = await page.evaluate(() => fetch('/api/resume/current').then((r) => r.json()))
  expect(JSON.stringify(beforeText)).not.toContain('覆盖团队核心页面方向')

  // 打开建议确认面（04 流程），逐条接受
  // 解析会把日期标题行与列表行拆成独立条目：变更发生在工作经历条目 2（entry_index 1）
  await page.getByTestId('open-suggestion-review').click()
  const review = page.getByTestId('suggestion-review-dialog')
  await expect(review).toBeVisible()
  const item = page.locator('[data-testid^="suggestion-item-work_experience-1-"]').first()
  await expect(item).toBeVisible()
  await item.getByRole('button', { name: '接受' }).click()
  await expect(review.getByText('已写入当前简历版本，并生成一条修改历史。')).toBeVisible()

  // 接受后写入内容出现在结构化简历，且生成修改历史
  const afterText = await page.evaluate(() => fetch('/api/resume/current').then((r) => r.json()))
  expect(JSON.stringify(afterText)).toContain('覆盖团队核心页面方向')
  const history = await page.evaluate(() => fetch('/api/resume/current/history').then((r) => r.json()))
  expect(JSON.stringify(history)).toContain('接受 AI 建议')
})

targetedFixture('岗位目标编辑后旧定向优化记录标记基于旧目标且快照不变', async ({ page, targetedService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟定向优化外发旅程，需要真实后端')

  await clearAll(page)
  await seedConfig(page, targetedService.baseUrl)
  await seedResumeAndTarget(page, '目标编辑定向优化简历')

  await page.goto('/targeted-optimization')
  await page.getByTestId('start-targeted-button').click()
  await page.getByRole('dialog', { name: '确认岗位定向优化' }).getByRole('button', { name: '确认并发送' }).click()
  await expect(page.getByText('岗位定向优化记录已保存', { exact: true })).toBeVisible()
  const successDialog = page.getByRole('dialog', { name: '确认岗位定向优化' })
  await successDialog.getByRole('button', { name: '关闭' }).click()
  await expect(successDialog).toBeHidden()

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

  await page.goto('/targeted-optimization')
  await expect(page.getByTestId('targeted-record-stale')).toContainText('基于旧目标')
  await expect(page.getByTestId('targeted-record-stale')).not.toContainText('基于旧内容')
})

targetedFixture('未选择岗位目标时不能发起定向优化', async ({ page, targetedService }) => {
  test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟定向优化外发旅程，需要真实后端')

  await clearAll(page)
  await seedConfig(page, targetedService.baseUrl)
  await seedResumeAndTarget(page, '未选目标定向优化简历')

  await page.getByTestId('job-targets-button').click()
  const dialog = page.getByRole('dialog', { name: '岗位目标', exact: true })
  const targetItem = dialog.getByRole('listitem').filter({ hasText: '高级前端工程师' }).first()
  await targetItem.getByRole('button', { name: /^取消选择/ }).click()
  await dialog.getByRole('button', { name: '关闭' }).click()

  await page.goto('/targeted-optimization')
  await expect(page.getByTestId('start-targeted-button')).toBeDisabled()
  await expect(page.getByText('请先在「岗位目标」中选择一个已保存岗位目标。')).toBeVisible()
  expect(targetedService.requests).toHaveLength(0)
})

test('mock 模式：完成定向优化旅程并按岗位目标筛选记录', async ({ page }) => {
  test.skip(process.env.MOCK_API !== '1', '该旅程依赖 mock-api 的定向优化任务模拟')

  await clearAll(page)
  await seedConfig(page, 'http://127.0.0.1:9/v1')
  await seedResumeAndTarget(page, 'mock 定向优化简历')

  await page.goto('/targeted-optimization')
  await expect(page.getByRole('heading', { name: '岗位定向优化', level: 1 })).toBeVisible()
  await expect(page.getByText('已选岗位目标：高级前端工程师')).toBeVisible()
  await page.getByTestId('start-targeted-button').click()
  const preview = page.getByRole('dialog', { name: '确认岗位定向优化' })
  await expect(preview).toContainText('实际发送文本预览')
  await expect(preview).toContainText('接收服务：http://127.0.0.1:9/v1')
  await preview.getByRole('button', { name: '确认并发送' }).click()

  await expect(page.getByText('岗位定向优化记录已保存', { exact: true })).toBeVisible()
  await expect(page.getByTestId('targeted-missing-keyword')).toHaveText(['页面开发'])

  await expect(page.getByTestId('targeted-record-item')).toHaveCount(1)
  await page.getByTestId('targeted-target-filter').selectOption({ label: '高级前端工程师' })
  await expect(page.getByTestId('targeted-record-item')).toHaveCount(1)
  await page.getByTestId('targeted-target-filter').selectOption({ label: '全部岗位目标' })
  await expect(page.getByTestId('targeted-record-item')).toHaveCount(1)
})
