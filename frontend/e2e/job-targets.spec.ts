import { createServer, type Server } from 'node:http'
import { expect, test, type Page } from '@playwright/test'

// V1 工单 07：岗位目标用户旅程。
// 创建/编辑/选择/删除影响与持久化在真实后端与 mock 下均可运行；
// 自我评价优化预填需要真实后端解析出自我评价模块，mock 模式显式 skip。
// mock 模式下运行中的三条旅程改用本文件内的 page.route 自包含桩
// （export-resume-documents.spec 同款）：mock-api.mjs 是多 worker 共享的
// 全局单例，其它规范的 clear-all/删除旅程会中途清掉本测试的数据。

type ControlledModel = {
  baseUrl: string
  requestCount: () => number
}

const controlledModelTest = test.extend<{ controlledModel: ControlledModel }>({
  controlledModel: async ({}, use) => {
    let requests = 0
    const server: Server = createServer((request, response) => {
      const chunks: Buffer[] = []
      request.on('data', (chunk) => chunks.push(chunk))
      request.on('end', () => {
        requests += 1
        response.setHeader('Content-Type', 'application/json')
        response.end(
          JSON.stringify({
            id: 'chatcmpl-job-target-test',
            object: 'chat.completion',
            created: 1,
            model: 'controlled-model',
            choices: [
              {
                index: 0,
                message: { role: 'assistant', content: '认真负责、注重细节的工程师，具备良好的团队协作能力。' },
                finish_reason: 'stop',
              },
            ],
          }),
        )
      })
    })
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    if (!address || typeof address === 'string') throw new Error('无法启动可控 OpenAI-compatible 服务')
    await use({ baseUrl: `http://127.0.0.1:${address.port}/v1`, requestCount: () => requests })
    await new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())))
  },
})

const RAW_WITH_SELF_EVAL = [
  '## 工作经历',
  '星河科技｜工程师',
  '- 负责服务开发',
  '',
  '## 自我评价',
  '认真负责的工程师。',
  '',
  '## 技能清单',
  'Python、FastAPI',
].join('\n')

const MOCK_SKIP_SELF_EVAL = 'mock-api 不解析自我评价模块，需要真实后端'

const JD_TEXT = ['高级前端工程师', '', '负责团队核心页面开发。', '任职要求：', '- 5 年以上经验'].join('\n')

function targetsDialog(page: Page) {
  return page.getByRole('dialog', { name: '岗位目标', exact: true })
}

async function openTargets(page: Page) {
  await page.getByTestId('job-targets-button').click()
  await expect(targetsDialog(page)).toBeVisible()
}

/** 归一化：清空全部数据后建立一份指定版本（可带内容），并重新加载页面。 */
async function resetToVersion(page: Page, name: string, rawText?: string) {
  await page.goto('/')
  await page.evaluate(
    async ({ name, rawText }) => {
      await fetch('/api/clear-all', { method: 'DELETE' })
      if (rawText) {
        await fetch('/api/resume/current', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ raw_text: rawText, version_name: name }),
        })
      } else {
        await fetch('/api/resume-versions', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name }),
        })
      }
    },
    { name, rawText },
  )
  await page.reload()
}

/** 经 API 播种已确认外发的模型配置。 */
async function seedConfig(page: Page, baseUrl: string): Promise<number> {
  const configId = await page.evaluate(async (baseUrl) => {
    const configResp = await fetch('/api/model-configs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: `岗位目标旅程配置-${Date.now()}`, base_url: baseUrl, model_name: 'controlled-model', api_key: 'sk-job-target-e2e' }),
    })
    const config = (await configResp.json()).config as { id: number }
    await fetch(`/api/model-configs/${config.id}/select`, { method: 'POST' })
    await fetch(`/api/model-configs/${config.id}/confirm-resume-outbound`, { method: 'POST' })
    return config.id
  }, baseUrl)
  return configId
}

type StubVersion = {
  id: number
  name: string
  is_selected: boolean
  content: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

type StubTarget = {
  id: number
  resume_id: number
  position_name: string
  jd: string
  company: string | null
  created_at: string
  updated_at: string
}

function stubFirstNonemptyLine(value: string): string {
  for (const line of value.split('\n')) {
    const stripped = line.trim()
    if (stripped) return stripped
  }
  return ''
}

/**
 * mock 模式专用：把 /api/** 拦截为本测试私有的内存实现（隔离真后端不装桩）。
 *
 * 为什么不用共享的 mock-api.mjs：它为整个 mock 套件（默认多 worker）持有
 * 一份全局内存状态，delete-and-clear 等旅程的 clear-all/删除会把本测试的
 * 版本与岗位目标中途清掉（复现：full mock 中 create 后 listitem 消失）。
 * export-resume-documents.spec 已用 page.route 自包含桩规避同一问题。
 * 桩内语义与 mock-api.mjs 保持一致（含 JD 首行默认名），断言一字不改；
 * 真后端语义由 isolated 套件与 pytest 覆盖。
 */
async function installSelfContainedApi(page: Page) {
  let seq = 1
  let stamp = 0
  const versions: StubVersion[] = []
  const targets: StubTarget[] = []
  const now = () => {
    stamp += 1
    return new Date(Date.now() + stamp).toISOString()
  }
  const stripVersion = (v: StubVersion) => ({
    id: v.id,
    name: v.name,
    job_category: null,
    target_role: null,
    industry: null,
    company: null,
    is_selected: v.is_selected,
    is_blank: !v.content,
    is_stale: false,
    created_at: v.created_at,
    updated_at: v.updated_at,
  })

  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const method = request.method()
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body as Record<string, unknown> })
    const fail = (detail: string, status: number) => json({ detail }, status)
    const selected = () => versions.find((v) => v.is_selected) ?? null

    let match = path.match(/^\/api\/resume-versions\/(\d+)\/job-targets$/)
    if (match && method === 'GET') {
      const versionId = Number(match[1])
      if (!versions.some((v) => v.id === versionId)) return fail('简历版本不存在。', 404)
      const list = targets
        .filter((t) => t.resume_id === versionId)
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id)
      return json({ targets: list })
    }
    if (match && method === 'POST') {
      const versionId = Number(match[1])
      if (!versions.some((v) => v.id === versionId)) return fail('简历版本不存在。', 404)
      const data = (request.postDataJSON() ?? {}) as { jd?: string; position_name?: string; company?: string | null }
      const jd = String(data.jd ?? '')
      if (!jd.trim()) return fail('JD 不能为空。', 422)
      const target: StubTarget = {
        id: seq++,
        resume_id: versionId,
        position_name: String(data.position_name ?? '').trim() || stubFirstNonemptyLine(jd).slice(0, 200),
        jd,
        company: data.company ? String(data.company).trim() : null,
        created_at: now(),
        updated_at: now(),
      }
      targets.push(target)
      return json({ target })
    }

    match = path.match(/^\/api\/job-targets\/(\d+)$/)
    if (match && method === 'PUT') {
      const targetId = Number(match[1])
      const target = targets.find((t) => t.id === targetId)
      if (!target) return fail('岗位目标不存在。', 404)
      const data = (request.postDataJSON() ?? {}) as { position_name?: string | null; jd?: string; company?: string | null }
      if ('jd' in data) {
        const jd = String(data.jd ?? '')
        if (!jd.trim()) return fail('JD 不能为空。', 422)
        target.jd = jd
      }
      if ('position_name' in data) {
        const name = String(data.position_name ?? '').trim()
        target.position_name = name || stubFirstNonemptyLine(target.jd).slice(0, 200)
      }
      if ('company' in data) target.company = data.company ? String(data.company).trim() : null
      target.updated_at = now()
      return json({ target })
    }
    if (match && method === 'DELETE') {
      const targetId = Number(match[1])
      const index = targets.findIndex((t) => t.id === targetId)
      if (index < 0) return fail('岗位目标不存在。', 404)
      targets.splice(index, 1)
      return json({ deleted: true, cancelled_running_tasks: 0 })
    }

    match = path.match(/^\/api\/job-targets\/(\d+)\/deletion-impact$/)
    if (match && method === 'GET') {
      const targetId = Number(match[1])
      const target = targets.find((t) => t.id === targetId)
      if (!target) return fail('岗位目标不存在。', 404)
      return json({ target, tasks: 0, running_tasks: 0, bound_records: {} })
    }

    if (path === '/api/clear-all' && method === 'DELETE') {
      versions.length = 0
      targets.length = 0
      return json({ deleted: true, cancelled_running_tasks: 0 })
    }

    if (path === '/api/resume/current' && method === 'GET') {
      return json({ resume: selected()?.content ?? null })
    }
    if (path === '/api/resume/current' && method === 'PUT') {
      const data = (request.postDataJSON() ?? {}) as { raw_text: string; version_name?: string }
      const content = {
        rawText: data.raw_text,
        sections: [],
        unrecognizedSegments: [],
        parseStatus: 'parsed',
        parseError: null,
        rawRevision: 1,
        structureRevision: 1,
        parsedFromRawRevision: 1,
        isStale: false,
      }
      let current = selected()
      if (!current) {
        const name = String(data.version_name ?? '').trim()
        if (!name) return fail('版本名称不能为空', 422)
        versions.forEach((v) => {
          v.is_selected = false
        })
        current = { id: seq++, name, is_selected: true, content, created_at: now(), updated_at: now() }
        versions.push(current)
      } else {
        current.content = content
        current.updated_at = now()
      }
      return json({ resume: content })
    }

    if (path === '/api/resume-versions' && method === 'GET') {
      const sorted = [...versions].sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id)
      return json({ versions: sorted.map(stripVersion), selected_id: selected()?.id ?? null })
    }
    if (path === '/api/resume-versions' && method === 'POST') {
      const data = (request.postDataJSON() ?? {}) as { name?: string }
      const name = String(data.name ?? '').trim()
      if (!name) return fail('版本名称不能为空', 422)
      versions.forEach((v) => {
        v.is_selected = false
      })
      const version: StubVersion = { id: seq++, name, is_selected: true, content: null, created_at: now(), updated_at: now() }
      versions.push(version)
      return json({ version: stripVersion(version) })
    }

    match = path.match(/^\/api\/resume-versions\/(\d+)$/)
    if (match && method === 'DELETE') {
      const versionId = Number(match[1])
      const index = versions.findIndex((v) => v.id === versionId)
      if (index < 0) return fail('简历版本不存在。', 404)
      if (versions.length <= 1) return fail('至少保留一份简历版本；如需清空请使用「清空全部数据」。', 409)
      versions.splice(index, 1)
      for (let i = targets.length - 1; i >= 0; i -= 1) {
        if (targets[i].resume_id === versionId) targets.splice(i, 1)
      }
      if (!versions.some((v) => v.is_selected)) {
        const rest = [...versions].sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id)
        if (rest[0]) rest[0].is_selected = true
      }
      return json({ deleted: true, cancelled_running_tasks: 0, selected_id: selected()?.id ?? null })
    }

    if (path === '/api/running-tasks' && method === 'GET') return json({ tasks: [], count: 0 })
    if (path === '/api/model-configs' && method === 'GET') return json({ configs: [] })
    if (path === '/api/health') return json({ status: 'ok' })
    return fail('Not found', 404)
  })
}

/** 按运行模式准备页面：mock 模式先装自包含桩，两种模式都执行同一归一化流程。 */
async function preparePage(page: Page, name: string, rawText?: string) {
  if (process.env.MOCK_API === '1') await installSelfContainedApi(page)
  await resetToVersion(page, name, rawText)
}

controlledModelTest('用户可新建多个岗位目标：JD 首行默认名、公司可选、空 JD 被拒绝', async ({ page }) => {
  await preparePage(page, '目标创建版本', RAW_WITH_SELF_EVAL)
  await openTargets(page)
  const dialog = targetsDialog(page)

  // 空 JD 被拒绝
  await dialog.getByRole('button', { name: '新建岗位目标' }).click()
  await expect(dialog.getByText('JD 不能为空')).toBeVisible()

  // 新建：名称留空 → 默认取 JD 第一行非空内容
  await page.getByTestId('new-target-jd').fill(JD_TEXT)
  await page.getByTestId('new-target-company').fill('示例科技')
  await page.getByTestId('create-target-button').click()
  const first = dialog.getByRole('listitem').filter({ hasText: '高级前端工程师' })
  await expect(first).toBeVisible()
  await expect(first).toContainText('示例科技')
  // 首个目标自动成为已选目标（本地预填便利）
  await expect(first.getByText('已选择')).toBeVisible()

  // 第二个目标：显式名称 + 无公司
  await page.getByTestId('new-target-jd').fill('产品经理\n做规划')
  await page.getByTestId('new-target-name').fill('产品经理（专家）')
  await page.getByTestId('create-target-button').click()
  await expect(dialog.getByRole('listitem').filter({ hasText: '产品经理（专家）' })).toBeVisible()
  expect(await dialog.getByRole('listitem').count()).toBe(2)

  // 关闭重开：列表持久化（服务端落库）
  await dialog.getByRole('button', { name: '关闭' }).click()
  await openTargets(page)
  expect(await targetsDialog(page).getByRole('listitem').count()).toBe(2)
})

controlledModelTest('用户可编辑岗位目标，修改自动保存并在重开对话框后仍可见', async ({ page }) => {
  await preparePage(page, '目标编辑版本', RAW_WITH_SELF_EVAL)
  await page.evaluate(async (jd) => {
    const list = (await (await fetch('/api/resume-versions')).json()) as { selected_id: number }
    await fetch(`/api/resume-versions/${list.selected_id}/job-targets`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jd }),
    })
  }, JD_TEXT)
  await openTargets(page)
  const dialog = targetsDialog(page)
  const item = dialog.getByRole('listitem').first()
  await expect(item).toContainText('高级前端工程师')
  await item.getByRole('button', { name: '编辑' }).click()
  // 表单 aria-label 跟随目标名称变化，用前缀定位保持稳定
  const form = dialog.locator('form[aria-label^="编辑"]')
  await expect(form).toBeVisible()

  // 职位名称自动保存
  await form.getByLabel('职位名称').fill('资深前端工程师')
  await expect(form.getByText('已保存')).toBeVisible()
  await expect(item).toContainText('资深前端工程师')

  // 招聘公司自动保存
  await form.getByLabel('招聘公司').fill('新公司')
  await expect(form.getByText('已保存')).toBeVisible()

  // 关闭重开：修改已持久化
  await form.getByRole('button', { name: '完成编辑' }).click()
  await dialog.getByRole('button', { name: '关闭' }).click()
  await openTargets(page)
  const reopened = targetsDialog(page).getByRole('listitem').filter({ hasText: '资深前端工程师' })
  await expect(reopened).toContainText('新公司')

  // 页面级重载后仍在（本地持久化跨重启可见的一部分；服务端数据在 MySQL）
  await targetsDialog(page).getByRole('button', { name: '关闭' }).click()
  await page.reload()
  await openTargets(page)
  await expect(targetsDialog(page).getByRole('listitem').filter({ hasText: '资深前端工程师' })).toBeVisible()
})

controlledModelTest('选择岗位目标后自我评价优化的目标岗位预填，可编辑或清空走通用表达', async ({ page, controlledModel }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP_SELF_EVAL)

  await preparePage(page, '自我评价版本', RAW_WITH_SELF_EVAL)
  await seedConfig(page, controlledModel.baseUrl)
  // 配置经 API 播种；重新加载让录入页的模型配置列表刷新，自我评价优化入口的
  // “已选模型配置”校验才可通过（与 :229 用例 reload 后再发起的模式一致）
  await page.reload()

  // 新建并选择岗位目标
  await openTargets(page)
  await page.getByTestId('new-target-jd').fill(JD_TEXT)
  await page.getByTestId('create-target-button').click()
  const targetItem = targetsDialog(page).getByRole('listitem').filter({ hasText: '高级前端工程师' })
  await expect(targetItem.getByText('已选择')).toBeVisible()
  await targetsDialog(page).getByRole('button', { name: '关闭' }).click()

  // 打开自我评价优化：目标岗位预填已选目标的职位名称
  await page.getByTestId('optimize-self-evaluation').click()
  const dialog = page.getByRole('dialog', { name: '确认自我评价优化', exact: true })
  await expect(dialog).toBeVisible()
  const positionField = page.getByTestId('self-eval-target-position')
  await expect(positionField).toHaveValue('高级前端工程师')

  // 清空目标岗位后确认发送：请求不携带目标岗位（通用表达）
  const captured: Array<Record<string, unknown>> = []
  await page.route('**/api/optimization-tasks', async (route) => {
    if (route.request().method() === 'POST') {
      captured.push((route.request().postDataJSON() ?? {}) as Record<string, unknown>)
    }
    await route.continue()
  })
  await positionField.fill('')
  await dialog.getByRole('button', { name: '确认并发送' }).click()
  await expect(dialog.getByText(/任务状态：succeeded/)).toBeVisible()
  expect(captured).toHaveLength(1)
  expect(captured[0].target_position === undefined || captured[0].target_position === '').toBe(true)
  await dialog.getByRole('button', { name: '关闭' }).click()

  // 再次打开：仍按已选目标预填（选择未被清空操作影响）
  await page.getByTestId('optimize-self-evaluation').click()
  await expect(page.getByTestId('self-eval-target-position')).toHaveValue('高级前端工程师')
  await page.getByRole('dialog', { name: '确认自我评价优化', exact: true }).getByRole('button', { name: '取消' }).click()
})

controlledModelTest('编辑目标岗位后发起自我评价优化携带修改后的名称', async ({ page, controlledModel }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP_SELF_EVAL)

  await preparePage(page, '目标改名版本', RAW_WITH_SELF_EVAL)
  await seedConfig(page, controlledModel.baseUrl)
  await page.evaluate(async (jd) => {
    const list = (await (await fetch('/api/resume-versions')).json()) as { selected_id: number }
    const resp = await fetch(`/api/resume-versions/${list.selected_id}/job-targets`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jd }),
    })
    const target = (await resp.json()).target as { id: number }
    await fetch(`/api/job-targets/${target.id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ position_name: '改名后的前端专家' }),
    })
    localStorage.setItem('offresume_job_target_selection', JSON.stringify({ [String(list.selected_id)]: target.id }))
  }, JD_TEXT)
  await page.reload()

  const captured: Array<Record<string, unknown>> = []
  await page.route('**/api/optimization-tasks', async (route) => {
    if (route.request().method() === 'POST') {
      captured.push((route.request().postDataJSON() ?? {}) as Record<string, unknown>)
    }
    await route.continue()
  })
  await page.getByTestId('optimize-self-evaluation').click()
  await expect(page.getByTestId('self-eval-target-position')).toHaveValue('改名后的前端专家')
  await page.getByRole('dialog', { name: '确认自我评价优化', exact: true }).getByRole('button', { name: '确认并发送' }).click()
  await expect(page.getByRole('dialog', { name: '确认自我评价优化', exact: true }).getByText(/任务状态：succeeded/)).toBeVisible()
  expect(captured[0].target_position).toBe('改名后的前端专家')
})

controlledModelTest('删除前展示影响预览，确认后删除目标且不影响其他目标与简历内容', async ({ page }) => {
  await preparePage(page, '删除目标版本', RAW_WITH_SELF_EVAL)
  await page.evaluate(async (jd) => {
    const list = (await (await fetch('/api/resume-versions')).json()) as { selected_id: number }
    for (const name of ['前端工程师', '产品经理']) {
      await fetch(`/api/resume-versions/${list.selected_id}/job-targets`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ jd: `${name}\n描述`, position_name: name }),
      })
    }
  }, JD_TEXT)
  await openTargets(page)
  const dialog = targetsDialog(page)

  await dialog.getByRole('listitem').filter({ hasText: '产品经理' }).getByRole('button', { name: '删除产品经理' }).click()
  const impact = page.getByRole('dialog', { name: '确认删除岗位目标', exact: true })
  await expect(impact).toBeVisible()
  await expect(impact).toContainText('产品经理')
  await expect(impact).toContainText('其他岗位目标、简历内容与版本不受影响')
  await impact.getByTestId('confirm-delete-target').click()
  await expect(impact).toBeHidden()

  // 目标删除、另一目标与简历内容保留
  await expect(dialog.getByRole('listitem').filter({ hasText: '产品经理' })).toHaveCount(0)
  await expect(dialog.getByRole('listitem').filter({ hasText: '前端工程师' })).toBeVisible()
  await dialog.getByRole('button', { name: '关闭' }).click()
  await expect(page.getByLabel('原始简历文本')).toHaveValue(/认真负责的工程师/)

  // 删除所属简历版本 → 其岗位目标一并删除（版本级联）
  const cascade = await page.evaluate(async () => {
    const list = (await (await fetch('/api/resume-versions')).json()) as { versions: Array<{ id: number; name: string }> }
    const dying = list.versions.find((v) => v.name === '删除目标版本')
    if (!dying) throw new Error('未找到将被删除的版本')
    const before = (await (await fetch(`/api/resume-versions/${dying.id}/job-targets`)).json()) as { targets: unknown[] }
    await fetch('/api/resume-versions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '幸存版本' }),
    })
    const del = await fetch(`/api/resume-versions/${dying.id}`, { method: 'DELETE' })
    const afterStatus = (await fetch(`/api/resume-versions/${dying.id}/job-targets`)).status
    return { beforeCount: before.targets.length, delStatus: del.status, afterStatus }
  })
  expect(cascade.beforeCount).toBe(1)
  expect(cascade.delStatus).toBe(200)
  expect(cascade.afterStatus).toBe(404)

  await page.reload()
  // 幸存版本的岗位目标为空 → 空状态提示
  await openTargets(page)
  await expect(targetsDialog(page).getByText('当前版本尚无岗位目标。粘贴 JD 新建后即可选择用于后续操作。')).toBeVisible()
})
