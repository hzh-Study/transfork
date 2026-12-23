import { createServer, type Server } from 'node:http'
import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT, handleFirstVersionDialog } from './helpers'

/**
 * 工单 09 求职配套文档旅程（真后端 + 受控模型服务）：
 * 选类型与输入 → 发送预览（身份默认过滤 + 按次放行）→ 生成独立记录 →
 * 需核实标记处理 → 编辑/历史 → 同类型第二份记录 → 导出（内容边界）→ 删除级联；
 * 失败不落库、用户主动重试沿用固定快照（task-retry 先例）。
 */

const RAW_RESUME = [
  '# 张三',
  '',
  '## 教育经历',
  '星河大学｜计算机科学与技术',
  '',
  '## 工作经历',
  '星河科技｜工程师',
  '- 负责服务开发',
  '',
  '联系方式：13800000000',
].join('\n')

const DOCUMENT_TEXT =
  '尊敬的招聘经理：\n\n我在星河科技负责服务开发，希望申请贵司职位。\n\n此致\n敬礼'

const UNVERIFIED_QUOTE = '希望申请贵司职位'

type ControlledModel = {
  baseUrl: string
  requestCount: () => number
  /** 前 N 次请求返回 500，之后成功（失败→重试旅程） */
  failFirst: (count: number) => void
}

const controlledModelTest = test.extend<{ controlledModel: ControlledModel }>({
  controlledModel: async ({}, use) => {
    let requests = 0
    let failuresLeft = 0
    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk: Buffer) => chunks.push(chunk))
      request.on('end', () => {
        requests += 1
        const body = JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown>
        if (failuresLeft > 0) {
          failuresLeft -= 1
          response.statusCode = 500
          response.setHeader('Content-Type', 'application/json')
          response.end(JSON.stringify({ error: { message: 'controlled failure' } }))
          return
        }
        // 非流式请求（如连通性测试）按 OpenAI 契约回普通 JSON；流式任务才回 SSE
        if (!body.stream) {
          response.statusCode = 200
          response.setHeader('Content-Type', 'application/json')
          response.end(
            JSON.stringify({
              id: 'chatcmpl-jobdoc-nonstream',
              object: 'chat.completion',
              created: 1,
              model: 'controlled-model',
              choices: [{ index: 0, message: { role: 'assistant', content: 'OK', finish_reason: 'stop' } }],
            }),
          )
          return
        }
        // 受控模型服务：流式返回求职文档 JSON + [DONE]（与 mock_openai job_document_ok 同形）
        response.setHeader('Content-Type', 'text/event-stream')
        response.setHeader('Cache-Control', 'no-cache')
        const payload = JSON.stringify({ document: DOCUMENT_TEXT, unverified: [{ quote: UNVERIFIED_QUOTE, reason: '输入资料未包含该申请结论' }] })
        const step = Math.max(1, Math.floor(payload.length / 3))
        for (let index = 0; index < payload.length; index += step) {
          const chunk = JSON.stringify({ choices: [{ delta: { content: payload.slice(index, index + step) } }] })
          response.write(`data: ${chunk}\n\n`)
        }
        response.write('data: [DONE]\n\n')
        response.end()
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('无法启动受控模型服务')
    await use({
      baseUrl: `http://127.0.0.1:${address.port}/v1`,
      requestCount: () => requests,
      failFirst: (count: number) => {
        failuresLeft = count
      },
    })
    await new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())))
  },
})

controlledModelTest.describe.configure({ timeout: FILE_WALL_TIMEOUT })

controlledModelTest(
  '求职文档全流程：预览身份过滤、生成、需核实、编辑、多记录、导出与删除',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', 'mock-api 不实现求职文档后端旅程，需要真实后端')

    // —— 干净状态 ——
    await page.goto('/')
    await page.evaluate(async () => {
      try {
        await fetch('/api/clear-all', { method: 'DELETE' })
      } catch {
        /* 无后端时由 skip 守卫处理 */
      }
    })

    // —— 模型配置 ——
    const configName = `求职文档旅程-${Date.now()}`
    await page.goto('/settings/models')
    await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await page.getByRole('button', { name: '新建配置' }).click()
    await page.getByLabel('配置名称').fill(configName)
    await page.getByLabel('Base URL').fill(controlledModel.baseUrl)
    await page.getByLabel('API Key').fill('sk-job-doc-e2e')
    await page.getByLabel('模型名称').fill('controlled-model')
    await page.getByRole('button', { name: '保存配置' }).click()
    const config = page.getByRole('article', { name: configName })
    await expect(config).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await config.getByRole('button', { name: '设为当前配置' }).click()
    await expect(config.getByText('当前配置')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    // 工单 11 AC5：新 AI 任务要求连通性测试成功——种子配置必须先测通
    await config.getByRole('button', { name: '测试连接' }).click()
    await page.getByRole('dialog', { name: '连接测试说明' }).getByRole('button', { name: '确认并测试' }).click()
    await expect(page.getByRole('status')).toContainText('连接成功', { timeout: NETWORK_ASSERT_TIMEOUT })

    // —— 简历 ——
    await page.goto('/')
    await page.getByLabel('原始简历文本').fill(RAW_RESUME)
    await page.getByRole('button', { name: '保存并解析' }).click()
    await handleFirstVersionDialog(page, '求职文档旅程简历')
    await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

    // —— 身份字段（经 API 播种；旅程聚焦文档页的过滤/放行行为） ——
    await page.evaluate(async () => {
      await fetch('/api/identity-fields', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: 'phone', value: '13800000000' }),
      })
    })

    // —— 打开求职文档页 ——
    await page.getByTestId('nav-job-documents').click()
    await expect(page.getByRole('heading', { name: '求职文档', level: 1 })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

    // —— 选类型 + 标题 + 上下文 ——
    await page.getByTestId('job-doc-type-cover_letter').check()
    await page.getByTestId('job-doc-title-input').fill('正式投递版')
    await page.getByTestId('job-doc-context-input').fill('请使用正式语气。')
    await expect(page.getByTestId('job-doc-preview-button')).toBeEnabled({ timeout: NETWORK_ASSERT_TIMEOUT })

    // —— 预览：最终外发文本 + 身份默认过滤 ——
    await page.getByTestId('job-doc-preview-button').click()
    const dialog = page.getByRole('dialog', { name: '发送预览' })
    await expect(dialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    const outbound = dialog.getByTestId('job-doc-outbound-text')
    await expect(outbound).toContainText('星河科技', { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(outbound).toContainText('请使用正式语气。')
    await expect(outbound).toContainText('[已过滤身份信息]')
    await expect(outbound).not.toContainText('13800000000')
    const identityFilter = dialog.getByTestId('job-doc-identity-filter')
    await expect(identityFilter).toContainText('已过滤')
    await expect(dialog.getByTestId('job-doc-preview-service')).toContainText('127.0.0.1')

    // —— 确认并发送 → 成功保存独立记录 ——
    await dialog.getByTestId('confirm-job-doc-send').click()
    await expect(dialog.getByTestId('job-doc-task-success')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await dialog.getByTestId('job-doc-close').click()

    const detail = page.getByTestId('job-doc-detail')
    await expect(detail).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    const editor = page.getByTestId('job-doc-content-editor')
    await expect(editor).toHaveValue(DOCUMENT_TEXT, { timeout: NETWORK_ASSERT_TIMEOUT })

    // —— 需核实标记：用户处理，不删原文 ——
    const marker = page.getByTestId('job-doc-marker-item')
    await expect(marker).toContainText(UNVERIFIED_QUOTE, { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(marker).toContainText('待处理')
    await page.getByTestId('job-doc-marker-confirm-m0').click()
    await expect(marker).toContainText('已核实（用户确认', { timeout: NETWORK_ASSERT_TIMEOUT })

    // —— 编辑只作用于本记录 + 历史版本 ——
    await editor.fill('我修改后的求职信正文。')
    await page.getByTestId('job-doc-save').click()
    await expect(page.getByTestId('job-doc-status')).toContainText('文档修改已保存', { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('job-doc-history-item')).toHaveCount(2, { timeout: NETWORK_ASSERT_TIMEOUT })

    // —— 同类型第二份记录（标题区分，重生成不覆盖） ——
    await page.getByTestId('job-doc-title-input').fill('内推沟通版')
    await expect(page.getByTestId('job-doc-preview-button')).toBeEnabled({ timeout: NETWORK_ASSERT_TIMEOUT })
    await page.getByTestId('job-doc-preview-button').click()
    await expect(dialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await dialog.getByTestId('confirm-job-doc-send').click()
    await expect(dialog.getByTestId('job-doc-task-success')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await dialog.getByTestId('job-doc-close').click()

    await expect(page.getByTestId('job-doc-record-item')).toHaveCount(2, { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('job-doc-record-item').filter({ hasText: '正式投递版' })).toHaveCount(1)
    await expect(page.getByTestId('job-doc-record-item').filter({ hasText: '内推沟通版' })).toHaveCount(1)

    // —— 导出：只含选定文档与必要标识，不含完整简历 ——
    await expect(detail.getByTestId('job-doc-export')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    const downloadPromise = page.waitForEvent('download')
    await detail.getByTestId('job-doc-export').click()
    const download = await downloadPromise
    const downloadPath = await download.path()
    expect(downloadPath).toBeTruthy()
    const exported = await readFile(downloadPath as string, 'utf-8')
    expect(exported).toContain('内推沟通版')
    expect(exported).toContain('求职信')
    expect(exported).toContain('需核实')
    expect(exported).not.toContain('星河大学')
    expect(exported).not.toContain('请使用正式语气。')

    // —— 删除级联：删第二份，只剩第一份 ——
    await detail.getByTestId('job-doc-delete').click()
    await expect(page.getByTestId('job-doc-status')).toContainText('求职文档已删除', { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('job-doc-record-item')).toHaveCount(1, { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('job-doc-record-item').filter({ hasText: '正式投递版' })).toHaveCount(1)
    await expect(detail).toHaveCount(0)

    // 连通性探测 1 次 + 业务外发 2 次（工单 11 AC5：种子配置先测通）
    expect(controlledModel.requestCount()).toBe(3)
  },
)

controlledModelTest(
  '模型服务失败不落库，用户主动重试沿用固定快照成功',
  async ({ page, controlledModel }) => {
    test.skip(process.env.MOCK_API === '1', 'mock-api 不模拟模型服务失败旅程，需要真实后端')

    await page.goto('/')
    await page.evaluate(async () => {
      try {
        await fetch('/api/clear-all', { method: 'DELETE' })
      } catch {
        /* 无后端时由 skip 守卫处理 */
      }
    })

    const configName = `求职文档重试-${Date.now()}`
    await page.goto('/settings/models')
    await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await page.getByRole('button', { name: '新建配置' }).click()
    await page.getByLabel('配置名称').fill(configName)
    await page.getByLabel('Base URL').fill(controlledModel.baseUrl)
    await page.getByLabel('API Key').fill('sk-job-doc-retry')
    await page.getByLabel('模型名称').fill('controlled-model')
    await page.getByRole('button', { name: '保存配置' }).click()
    const config = page.getByRole('article', { name: configName })
    await expect(config).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await config.getByRole('button', { name: '设为当前配置' }).click()
    await expect(config.getByText('当前配置')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    // 工单 11 AC5：新 AI 任务要求连通性测试成功——种子配置必须先测通
    await config.getByRole('button', { name: '测试连接' }).click()
    await page.getByRole('dialog', { name: '连接测试说明' }).getByRole('button', { name: '确认并测试' }).click()
    await expect(page.getByRole('status')).toContainText('连接成功', { timeout: NETWORK_ASSERT_TIMEOUT })
    // 连通性已测通后再打开失败开关：首个业务请求失败（工单 11 AC5 顺序要求）
    controlledModel.failFirst(1)

    await page.goto('/')
    await page.getByLabel('原始简历文本').fill(RAW_RESUME)
    await page.getByRole('button', { name: '保存并解析' }).click()
    await handleFirstVersionDialog(page, '求职文档重试简历')
    await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

    await page.getByTestId('nav-job-documents').click()
    await expect(page.getByRole('heading', { name: '求职文档', level: 1 })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

    await page.getByTestId('job-doc-type-cover_letter').check()
    await page.getByTestId('job-doc-title-input').fill('失败重试旅程')
    await page.getByTestId('job-doc-context-input').fill('固定上下文密语。')
    await expect(page.getByTestId('job-doc-preview-button')).toBeEnabled({ timeout: NETWORK_ASSERT_TIMEOUT })
    await page.getByTestId('job-doc-preview-button').click()

    const dialog = page.getByRole('dialog', { name: '发送预览' })
    await expect(dialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await dialog.getByTestId('confirm-job-doc-send').click()

    // 第一次请求 500 → 任务失败，不产生记录
    await expect(dialog.getByTestId('job-doc-task-status')).toContainText('failed', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(dialog.getByTestId('job-doc-task-error')).toContainText('模型服务错误', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(page.getByTestId('job-doc-record-item')).toHaveCount(0)

    // 失败后重试：预览固定快照（含原上下文），确认后第二次请求成功
    await dialog.getByTestId('job-doc-retry').click()
    await expect(dialog.getByTestId('job-doc-retry-snapshot')).toContainText('固定上下文密语。', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await dialog.getByTestId('job-doc-retry-confirm').click()
    await expect(dialog.getByTestId('job-doc-task-success')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await dialog.getByTestId('job-doc-close').click()

    await expect(page.getByTestId('job-doc-record-item')).toHaveCount(1, { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('job-doc-content-editor')).toHaveValue(DOCUMENT_TEXT, {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })

    // 连通性探测 1 次 + 业务外发 2 次（工单 11 AC5：种子配置先测通）
    expect(controlledModel.requestCount()).toBe(3)
  },
)
