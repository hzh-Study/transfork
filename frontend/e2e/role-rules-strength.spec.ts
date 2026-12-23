import { createServer, type Server } from 'node:http'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'
import { expect, test, type Page } from '@playwright/test'

// V1 工单 09：岗位规则与优化强度用户旅程（真实 FastAPI/可控模型服务）。
// mock 模式不模拟模型服务请求内容，按约定显式 skip，不静默降低断言。

const MOCK_SKIP = 'mock-api 不模拟可控模型服务的请求内容，需要真实后端'

type RecordingModel = {
  baseUrl: string
  /** 置 true 时第一次请求返回 500（触发任务失败，供重试旅程使用） */
  failFirst: boolean
  requestCount: () => number
  /** 每次请求 system 消息的完整内容（按收到顺序） */
  systemContents: () => string[]
}

// 可控 OpenAI 兼容服务：记录实际收到的请求体，可配置首轮 500。
const recordingModelTest = test.extend<{ recordingModel: RecordingModel }>({
  recordingModel: async ({}, use) => {
    const systems: string[] = []
    let requests = 0
    const model: RecordingModel = {
      baseUrl: '',
      failFirst: false,
      requestCount: () => requests,
      systemContents: () => [...systems],
    }
    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk: Buffer) => chunks.push(chunk))
      request.on('end', () => {
        requests += 1
        try {
          const body = JSON.parse(Buffer.concat(chunks).toString('utf8')) as {
            messages?: Array<{ role: string; content: string }>
          }
          const system = body.messages?.find((message) => message.role === 'system')
          if (system) systems.push(system.content)
        } catch {
          systems.push('')
        }
        response.setHeader('Content-Type', 'application/json')
        if (model.failFirst && requests === 1) {
          response.statusCode = 500
          response.end(JSON.stringify({ error: { message: 'controlled failure' } }))
          return
        }
        response.end(
          JSON.stringify({
            id: 'chatcmpl-role-rules',
            object: 'chat.completion',
            created: 1,
            model: 'recording-model',
            choices: [
              {
                index: 0,
                message: { role: 'assistant', content: '优化后的经历表述：负责服务开发与系统稳定性建设。' },
                finish_reason: 'stop',
              },
            ],
          }),
        )
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('无法启动可控模型服务')
    model.baseUrl = `http://127.0.0.1:${address.port}/v1`
    await use(model)
    await new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())))
  },
})

function versionsDialog(page: Page) {
  return page.getByRole('dialog', { name: '简历版本', exact: true })
}

async function openVersions(page: Page) {
  await page.getByTestId('versions-button').click()
  await expect(versionsDialog(page)).toBeVisible()
}

/** 归一化：清空全部数据后建立一份已解析的指定版本（真实后端）。 */
async function resetToVersion(page: Page, name: string, rawText: string) {
  await page.goto('/')
  await page.evaluate(
    async ({ name, rawText }) => {
      await fetch('/api/clear-all', { method: 'DELETE' })
      await fetch('/api/resume/current', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ raw_text: rawText, version_name: name }),
      })
    },
    { name, rawText },
  )
  await page.goto('/')
}

/** 通过版本编辑表单设置默认岗位类别（自动保存）。 */
async function setVersionDefaultCategory(page: Page, versionName: string, category: string) {
  await openVersions(page)
  const dialog = versionsDialog(page)
  await dialog.getByRole('listitem').filter({ hasText: versionName }).getByRole('button', { name: '编辑' }).click()
  const form = dialog.locator(`form[aria-label="编辑${versionName}信息"]`)
  await expect(form).toBeVisible()
  // el-select 的内层 input 被占位 span 覆盖会拦截点击；点占位文本展开下拉（与 resume-versions 用法一致）
  await form.getByText('七类岗位或通用').click()
  await page.getByRole('option', { name: category, exact: true }).click()
  await expect(form.getByText('已保存')).toBeVisible()
  await form.getByRole('button', { name: '完成编辑' }).click()
  await dialog.getByRole('button', { name: '关闭' }).click()
}

async function createModelConfig(page: Page, baseUrl: string, name: string) {
  await page.goto('/settings/models')
  await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible()
  await page.getByRole('button', { name: '新建配置' }).click()
  await page.getByLabel('配置名称').fill(name)
  await page.getByLabel('Base URL').fill(baseUrl)
  await page.getByLabel('API Key').fill('sk-role-rules-e2e')
  await page.getByLabel('模型名称').fill('recording-model')
  await page.getByRole('button', { name: '保存配置' }).click()
  const config = page.getByRole('article', { name })
  await expect(config).toBeVisible()
  await config.getByRole('button', { name: '设为当前配置' }).click()
  await expect(config.getByText('当前配置')).toBeVisible()
  // 三个调用方随后都在录入页断言/操作；配置页建完不返回会让后续定位落空
  await page.goto('/')
}

const RAW_RESUME = [
  '## 工作经历',
  '星河科技｜工程师',
  '- 负责服务开发',
  '',
  '## 自我评价',
  '认真负责的工程师。',
].join('\n')

recordingModelTest('单条优化可覆盖版本默认岗位类别与强度，实际外发提示随之变化且版本默认不变', async ({
  page,
  recordingModel,
}) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '规则强度简历', RAW_RESUME)
  await createModelConfig(page, recordingModel.baseUrl, `规则强度配置-${Date.now()}`)
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toBeVisible()

  // 版本默认岗位类别 = 前端开发
  await setVersionDefaultCategory(page, '规则强度简历', '前端开发')

  // 单条优化对话框：预填版本默认类别与中度；作用范围提示可见
  await page.getByRole('button', { name: '优化此条经历' }).click()
  const dialog = page.getByRole('dialog', { name: '确认单条经历优化' })
  await expect(dialog).toContainText('实际发送文本预览')
  await expect(dialog.getByTestId('optimization-category')).toContainText('前端开发')
  await expect(dialog.getByTestId('optimization-strength')).toContainText('中度')
  await expect(dialog.getByTestId('role-rule-scope-note')).toContainText('不用于诊断、匹配或 ATS')

  // 单次覆盖：后端开发 + 深度
  await dialog.getByTestId('optimization-category').click()
  await page.getByRole('option', { name: '后端开发', exact: true }).click()
  await dialog.getByTestId('optimization-strength').click()
  await page.getByRole('option', { name: '深度', exact: true }).click()
  await dialog.getByRole('button', { name: '确认并发送' }).click()

  await expect(dialog).toContainText('任务状态：succeeded', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(dialog).toContainText('优化后的经历表述')

  // mock 服务实际收到的 system 提示：含覆盖类别/深度规则与事实边界
  expect(recordingModel.requestCount()).toBe(1)
  const [system] = recordingModel.systemContents()
  expect(system).toContain('岗位类别规则（后端开发）')
  expect(system).toContain('服务端职责、系统稳定性')
  expect(system).toContain('可重组段落并改写表达')
  expect(system).toContain('不得增加输入没有依据的事实、数字、时间、技能或成果')
  expect(system).not.toContain('界面实现、交互体验')

  // 覆盖不改版本默认类别
  await dialog.getByRole('button', { name: '关闭' }).click()
  await openVersions(page)
  const item = versionsDialog(page).getByRole('listitem').filter({ hasText: '规则强度简历' })
  await expect(item).toContainText('岗位类别：前端开发')
  await versionsDialog(page).getByRole('button', { name: '关闭' }).click()
})

recordingModelTest('自我评价优化与全文润色同样使用类别与强度选择', async ({ page, recordingModel }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '润色规则简历', RAW_RESUME)
  await createModelConfig(page, recordingModel.baseUrl, `润色规则配置-${Date.now()}`)
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toBeVisible()
  await setVersionDefaultCategory(page, '润色规则简历', '产品经理')

  // 自我评价对话框：同样预填类别与强度（不发送，仅验证选择面）
  await page.getByRole('button', { name: '优化自我评价' }).click()
  const selfEvalDialog = page.getByRole('dialog', { name: '确认自我评价优化' })
  await expect(selfEvalDialog.getByTestId('optimization-category')).toContainText('产品经理')
  await expect(selfEvalDialog.getByTestId('optimization-strength')).toContainText('中度')
  await selfEvalDialog.getByRole('button', { name: '取消' }).click()

  // 全文润色：预填版本默认 + 中度；改为通用 + 轻度后发送
  await page.getByRole('button', { name: '全文润色' }).click()
  const polishDialog = page.getByRole('dialog', { name: '确认全文润色' })
  await expect(polishDialog).toContainText('实际发送文本预览')
  await expect(polishDialog.getByTestId('polish-category')).toContainText('产品经理')
  await expect(polishDialog.getByTestId('polish-strength')).toContainText('中度')
  await polishDialog.getByTestId('polish-category').click()
  await page.getByRole('option', { name: '通用', exact: true }).click()
  await polishDialog.getByTestId('polish-strength').click()
  await page.getByRole('option', { name: '轻度', exact: true }).click()
  await polishDialog.getByRole('button', { name: '确认并发送' }).click()

  await expect(polishDialog).toContainText('任务状态：succeeded', { timeout: NETWORK_ASSERT_TIMEOUT })

  expect(recordingModel.requestCount()).toBe(1)
  const [system] = recordingModel.systemContents()
  expect(system).toContain('岗位类别规则（通用）')
  expect(system).toContain('只润色措辞，保持段落顺序与要点顺序不变')
  expect(system).toContain('未识别内容片段') // 润色的未识别内容保留约束仍在
  expect(system).toContain('不添加输入没有依据的事实、数字、时间、技能或成果')
})

recordingModelTest('失败重试沿用原任务的岗位类别与优化强度参数', async ({ page, recordingModel }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  recordingModel.failFirst = true
  await resetToVersion(page, '重试规则简历', RAW_RESUME)
  await createModelConfig(page, recordingModel.baseUrl, `重试规则配置-${Date.now()}`)
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toBeVisible()
  await setVersionDefaultCategory(page, '重试规则简历', '运营')

  await page.getByRole('button', { name: '优化此条经历' }).click()
  const dialog = page.getByRole('dialog', { name: '确认单条经历优化' })
  await expect(dialog).toContainText('实际发送文本预览')
  await dialog.getByRole('button', { name: '确认并发送' }).click()

  // 第一次请求 500 → failed → 重试 → 第二次成功
  await expect(dialog).toContainText('任务状态：failed', { timeout: NETWORK_ASSERT_TIMEOUT })
  await dialog.getByRole('button', { name: '重试' }).click()
  await expect(dialog).toContainText('重试将创建新任务，原任务状态保留不变')
  await dialog.getByRole('button', { name: '确认重试' }).click()
  await expect(dialog).toContainText('任务状态：succeeded', { timeout: NETWORK_ASSERT_TIMEOUT })

  // 两次请求的 system 提示一致：类别与强度参数被重试沿用
  expect(recordingModel.requestCount()).toBe(2)
  const [first, second] = recordingModel.systemContents()
  expect(first).toContain('岗位类别规则（运营）')
  expect(first).toContain('优化强度为中度')
  expect(second).toBe(first)
})
