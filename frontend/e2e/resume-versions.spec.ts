import { createServer, type Server } from 'node:http'
import { expect, test, type Page } from '@playwright/test'

// V1 工单 01：简历版本用户旅程（真实 FastAPI/MySQL）。
// mock 模式不模拟完整版本语义，按约定显式 skip，不静默降低断言。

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
            id: 'chatcmpl-version-test',
            object: 'chat.completion',
            created: 1,
            model: 'controlled-model',
            choices: [
              {
                index: 0,
                message: { role: 'assistant', content: '星河科技｜资深工程师\n• 负责服务开发（版本优化结果）' },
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

const RAW_WITH_WORK = [
  '## 工作经历',
  '星河科技｜工程师',
  '- 负责服务开发',
  '',
  '## 技能清单',
  'Python、FastAPI',
].join('\n')

const MOCK_SKIP = 'mock-api 不模拟简历版本旅程，需要真实后端'

function versionsDialog(page: Page) {
  return page.getByRole('dialog', { name: '简历版本', exact: true })
}

async function openVersions(page: Page) {
  await page.getByTestId('versions-button').click()
  await expect(versionsDialog(page)).toBeVisible()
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

/** 经 API 播种模型配置并跑一条成功的优化任务，使当前版本拥有一条优化记录。 */
async function seedRecord(page: Page, baseUrl: string) {
  const info = await page.evaluate(async (baseUrl) => {
    const configResp = await fetch('/api/model-configs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: `版本旅程配置-${Date.now()}`, base_url: baseUrl, model_name: 'controlled-model', api_key: 'sk-version-e2e' }),
    })
    const config = (await configResp.json()).config as { id: number }
    await fetch(`/api/model-configs/${config.id}/select`, { method: 'POST' })
    await fetch(`/api/model-configs/${config.id}/confirm-resume-outbound`, { method: 'POST' })
    const resume = (await (await fetch('/api/resume/current')).json()).resume as { rawRevision: number } | null
    if (!resume) throw new Error('当前没有简历，无法播种优化记录')
    const taskResp = await fetch('/api/optimization-tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        raw_revision: resume.rawRevision,
        section_type: 'work_experience',
        entry_index: 0,
        entry_text: '星河科技｜工程师\n- 负责服务开发',
        config_id: config.id,
      }),
    })
    const taskId = ((await taskResp.json()).task_id ?? null) as string | null
    if (!taskId) throw new Error(`创建优化任务失败：${JSON.stringify(await taskResp.json())}`)
    await fetch(`/api/optimization-tasks/${taskId}/start`, { method: 'POST' })
    for (let i = 0; i < 80; i += 1) {
      const task = (await (await fetch(`/api/optimization-tasks/${taskId}`)).json()) as { status: string }
      if (['succeeded', 'failed', 'cancelled', 'timeout'].includes(task.status)) return task.status
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
    return 'timeout-waiting'
  }, baseUrl)
  expect(info).toBe('succeeded')
}

controlledModelTest('MVP 旧数据首次启动迁移为「我的简历」，记录与内容保持可用', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)
  test.skip(
    process.env.OFFRESUME_MIGRATION_E2E !== '1',
    '需要 OFFRESUME_MIGRATION_E2E=1 且已用 scripts/seed_mvp_e2e.py 播种的迁移专用库',
  )

  await page.goto('/')
  // 迁移出的版本成为当前选中，导航可见
  await expect(page.getByTestId('versions-button')).toContainText('当前版本：我的简历')
  // 旧简历内容可用
  await expect(page.getByLabel('原始简历文本')).toHaveValue(/星河科技｜工程师/)
  // 旧记录迁移后归属「我的简历」且可查看
  await page.goto('/results')
  await expect(page.getByTestId('results-version-name')).toHaveText('我的简历')
  const payload = await page.evaluate(async () => {
    const results = (await (await fetch('/api/results')).json()) as { records: Array<{ resume_name?: string }> }
    const versionsPayload = (await (await fetch('/api/resume-versions')).json()) as {
      versions: Array<{ name: string; is_selected: boolean }>
    }
    return { recordCount: results.records.length, recordNames: results.records.map((r) => r.resume_name), versions: versionsPayload.versions }
  })
  expect(payload.recordCount).toBe(2)
  expect(payload.recordNames).toEqual(['我的简历', '我的简历'])
  expect(payload.versions).toHaveLength(1)
  expect(payload.versions[0].name).toBe('我的简历')
  expect(payload.versions[0].is_selected).toBe(true)

  // 版本列表只呈现这一份迁移版本
  await openVersions(page)
  await expect(versionsDialog(page).getByRole('listitem')).toHaveCount(1)
  await expect(versionsDialog(page).getByRole('listitem').filter({ hasText: '我的简历' })).toBeVisible()
})

controlledModelTest('用户可新建空白版本、切换版本，列表按更新时间倒序并标识当前选中', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '基础版本', '## 技能清单\n\n基础技能')
  await openVersions(page)
  const dialog = versionsDialog(page)

  // 空名称被拒绝
  await dialog.getByRole('button', { name: '新建空白版本' }).click()
  await expect(dialog.getByText('版本名称不能为空')).toBeVisible()

  // 新建成功 → 自动选中、带“空白”标识、排在最前
  await dialog.getByLabel('新版本名称').fill('投递-前端')
  await dialog.getByRole('button', { name: '新建空白版本' }).click()
  const created = dialog.getByRole('listitem').filter({ hasText: '投递-前端' })
  await expect(created).toBeVisible()
  await expect(created.getByText('当前选中')).toBeVisible()
  await expect(created.getByText('空白')).toBeVisible()
  const firstItem = await dialog.getByRole('listitem').first().innerText()
  expect(firstItem).toContain('投递-前端')

  // 切回基础版本 → 导航与内容随之切换
  await dialog.getByRole('listitem').filter({ hasText: '基础版本' }).getByRole('button', { name: '切换' }).click()
  await dialog.getByRole('button', { name: '关闭' }).click()
  await expect(page.getByTestId('versions-button')).toContainText('当前版本：基础版本')
  await expect(page.getByLabel('原始简历文本')).toHaveValue(/基础技能/)

  // 重新打开：选中状态服务端持久化
  await openVersions(page)
  await expect(versionsDialog(page).getByRole('listitem').filter({ hasText: '基础版本' }).getByText('当前选中')).toBeVisible()
})

controlledModelTest('用户可编辑版本元数据，修改后自动保存并显示保存状态', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '元数据版本', RAW_WITH_WORK)
  await openVersions(page)
  const dialog = versionsDialog(page)
  await dialog.getByRole('listitem').filter({ hasText: '元数据版本' }).getByRole('button', { name: '编辑' }).click()
  const form = dialog.locator('form[aria-label="编辑元数据版本信息"]')
  await expect(form).toBeVisible()

  // 目标岗位自动保存（列表同步展示即证明服务端已持久化）
  await form.getByLabel('目标岗位').fill('前端工程师')
  await expect(form.getByText('已保存')).toBeVisible()
  await expect(dialog.getByRole('listitem').filter({ hasText: '元数据版本' })).toContainText('前端工程师')

  // 岗位类别（七类之一）自动保存
  await form.getByText('七类岗位或通用').click()
  await page.getByRole('option', { name: '前端开发' }).click()
  await expect(form.getByText('已保存')).toBeVisible()

  // 投递公司自动保存
  await form.getByLabel('投递公司').fill('字节跳动')
  await expect(form.getByText('已保存')).toBeVisible()

  // 关闭重开：修改已持久化并在列表展示
  await dialog.getByRole('button', { name: '完成编辑' }).click()
  await dialog.getByRole('button', { name: '关闭' }).click()
  await openVersions(page)
  const item = versionsDialog(page).getByRole('listitem').filter({ hasText: '元数据版本' })
  await expect(item).toContainText('前端工程师')
  await expect(item).toContainText('字节跳动')
  await expect(item).toContainText('前端开发')
})

controlledModelTest('用户可复制简历版本：副本继承内容与元数据、名称加“副本”并自动选中', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '源版本', RAW_WITH_WORK)
  await page.evaluate(async () => {
    const list = (await (await fetch('/api/resume-versions')).json()) as { versions: Array<{ id: number }> }
    await fetch(`/api/resume-versions/${list.versions[0].id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_role: '后端工程师', company: '示例公司' }),
    })
  })
  await openVersions(page)
  const dialog = versionsDialog(page)
  await dialog.getByRole('listitem').filter({ hasText: '源版本' }).getByRole('button', { name: '复制' }).click()

  const copy = dialog.getByRole('listitem').filter({ hasText: '源版本 副本' })
  await expect(copy).toBeVisible()
  await expect(copy.getByText('当前选中')).toBeVisible()
  await expect(copy).toContainText('后端工程师')
  await expect(copy).toContainText('示例公司')
  await dialog.getByRole('button', { name: '关闭' }).click()

  // 副本继承原文内容
  await expect(page.getByTestId('versions-button')).toContainText('当前版本：源版本 副本')
  await expect(page.getByLabel('原始简历文本')).toHaveValue(/星河科技｜工程师/)
})

controlledModelTest('删除前显示影响，确认后级联清理；最后一份版本不可普通删除', async ({ page, controlledModel }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '将被删除', RAW_WITH_WORK)
  await seedRecord(page, controlledModel.baseUrl)
  // 再建一份备份版本（自动选中），然后把选中切回将被删除的版本
  await page.evaluate(async () => {
    await fetch('/api/resume-versions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '备份版本' }),
    })
    const list = (await (await fetch('/api/resume-versions')).json()) as { versions: Array<{ id: number; name: string }> }
    const target = list.versions.find((v) => v.name === '将被删除')
    if (target) await fetch(`/api/resume-versions/${target.id}/select`, { method: 'POST' })
  })
  await page.reload()

  await openVersions(page)
  const dialog = versionsDialog(page)
  await dialog
    .getByRole('listitem')
    .filter({ hasText: '将被删除' })
    .getByRole('button', { name: '删除将被删除', exact: true })
    .click()

  // 影响预览：版本名 + 关联记录/任务/输入快照计数
  const impact = page.getByRole('dialog', { name: '确认删除简历版本', exact: true })
  await expect(impact).toBeVisible()
  await expect(impact).toContainText('将被删除')
  await expect(impact).toContainText('优化记录：1 条')
  await expect(impact).toContainText('生成任务：1 个')
  await expect(impact).toContainText('输入快照 1 份')
  await impact.getByTestId('confirm-delete-version').click()
  await expect(impact).toBeHidden()

  // 级联：版本与记录消失，备份版本成为当前选中
  await expect(dialog.getByRole('listitem').filter({ hasText: '将被删除' })).toHaveCount(0)
  await expect(dialog.getByRole('listitem').filter({ hasText: '备份版本' })).toBeVisible()
  await dialog.getByRole('button', { name: '关闭' }).click()
  await expect(page.getByTestId('versions-button')).toContainText('当前版本：备份版本')
  await page.goto('/results')
  await expect(page.getByText('暂无结果记录。')).toBeVisible()

  // 最后一份版本：影响预览明确阻止，确认按钮不出现，API 同样 409
  await openVersions(page)
  await versionsDialog(page)
    .getByRole('listitem')
    .filter({ hasText: '备份版本' })
    .getByRole('button', { name: '删除备份版本', exact: true })
    .click()
  await expect(impact).toContainText('最后一份简历版本')
  await expect(impact.getByTestId('confirm-delete-version')).toHaveCount(0)
  await impact.getByRole('button', { name: '取消' }).click()
  const apiStatus = await page.evaluate(async () => {
    const list = (await (await fetch('/api/resume-versions')).json()) as { versions: Array<{ id: number }> }
    return fetch(`/api/resume-versions/${list.versions[0].id}`, { method: 'DELETE' }).then((r) => r.status)
  })
  expect(apiStatus).toBe(409)
})

controlledModelTest('结果只显示当前选中版本的数据并显示版本名', async ({ page, controlledModel }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '甲版本', RAW_WITH_WORK)
  await seedRecord(page, controlledModel.baseUrl)
  await page.evaluate(async () => {
    await fetch('/api/resume-versions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '乙版本' }),
    })
  })
  await page.reload()

  // 当前选中乙版本：结果为空，页头显示乙版本
  await page.goto('/results')
  await expect(page.getByTestId('results-version-name')).toHaveText('乙版本')
  await expect(page.getByText('暂无结果记录。')).toBeVisible()

  // 切回甲版本：记录出现并带版本名
  await openVersions(page)
  await versionsDialog(page).getByRole('listitem').filter({ hasText: '甲版本' }).getByRole('button', { name: '切换' }).click()
  await versionsDialog(page).getByRole('button', { name: '关闭' }).click()
  await page.goto('/results')
  await expect(page.getByTestId('results-version-name')).toHaveText('甲版本')
  await expect(page.getByText('版本：甲版本').first()).toBeVisible()
  const count = await page.evaluate(async () => ((await (await fetch('/api/results')).json()) as { records: unknown[] }).records.length)
  expect(count).toBe(1)
})

controlledModelTest('跨版本运行任务可通过全局入口发现并查看', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '任务版本', RAW_WITH_WORK)
  // 创建一个未启动的任务（created 状态即在途），不发真实模型请求
  await page.evaluate(async () => {
    const configResp = await fetch('/api/model-configs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: `在途任务配置-${Date.now()}`, base_url: 'http://127.0.0.1:9/v1', model_name: 'm', api_key: 'sk-pending' }),
    })
    const config = (await configResp.json()).config as { id: number }
    await fetch(`/api/model-configs/${config.id}/select`, { method: 'POST' })
    await fetch(`/api/model-configs/${config.id}/confirm-resume-outbound`, { method: 'POST' })
    const resume = (await (await fetch('/api/resume/current')).json()).resume as { rawRevision: number }
    await fetch('/api/optimization-tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        raw_revision: resume.rawRevision,
        section_type: 'work_experience',
        entry_index: 0,
        entry_text: '星河科技｜工程师\n- 负责服务开发',
        config_id: config.id,
      }),
    })
    // 切到另一版本，使任务属于“非当前选中”版本
    await fetch('/api/resume-versions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '切换后的版本' }),
    })
  })
  await page.reload()

  // 全局入口发现：导航出现运行中任务入口，对话框列出任务与所属版本
  await page.getByTestId('running-tasks-button').click()
  const running = page.getByRole('dialog', { name: '运行中任务', exact: true })
  await expect(running).toBeVisible()
  const taskItem = running.getByRole('listitem')
  await expect(taskItem).toHaveCount(1)
  await expect(taskItem).toContainText('任务版本')
  await expect(taskItem).toContainText('等待开始')

  // 查看入口：切换到任务所属版本
  await taskItem.getByRole('button', { name: '查看任务所属版本' }).click()
  await expect(page.getByTestId('versions-button')).toContainText('当前版本：任务版本')
})

controlledModelTest('清空后首次粘贴必须填写版本名称，成功后创建并选中；取消不留下半成品', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await page.goto('/')
  await page.evaluate(() => fetch('/api/clear-all', { method: 'DELETE' }))
  await page.reload()

  await page.getByLabel('原始简历文本').fill('## 技能清单\n\n全新技能')
  await page.getByRole('button', { name: /保存并解析/ }).click()

  const dialog = page.getByRole('dialog', { name: '先填写版本名称', exact: true })
  await expect(dialog).toBeVisible()

  // 空名称 → 报错且不创建版本
  await dialog.getByTestId('confirm-first-version').click()
  await expect(dialog.getByText('版本名称不能为空')).toBeVisible()
  let versions = await page.evaluate(async () => ((await (await fetch('/api/resume-versions')).json()) as { versions: unknown[] }).versions.length)
  expect(versions).toBe(0)

  // 取消 → 不留下半成品
  await dialog.getByTestId('cancel-first-version').click()
  await expect(dialog).toBeHidden()
  versions = await page.evaluate(async () => ((await (await fetch('/api/resume-versions')).json()) as { versions: unknown[] }).versions.length)
  expect(versions).toBe(0)

  // 填写名称确认 → 解析保存成功后创建并选中
  await page.getByRole('button', { name: /保存并解析/ }).click()
  await expect(dialog).toBeVisible()
  await dialog.getByTestId('first-version-name').fill('重新开始')
  await dialog.getByTestId('confirm-first-version').click()
  await expect(dialog).toBeHidden()
  await expect(page.getByLabel('原始简历文本')).toHaveValue(/全新技能/)
  await expect(page.getByTestId('versions-button')).toContainText('当前版本：重新开始')
  versions = await page.evaluate(async () => ((await (await fetch('/api/resume-versions')).json()) as { versions: unknown[] }).versions.length)
  expect(versions).toBe(1)
})

controlledModelTest('已有版本时粘贴替换先预览，取消与确认都不破坏记录归属', async ({ page, controlledModel }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '替换版本', RAW_WITH_WORK)
  await seedRecord(page, controlledModel.baseUrl)

  // 取消：结构化内容与记录保持不变
  await page.getByLabel('原始简历文本').fill('## 工作经历\n新公司｜产品经理\n- 全新的经历')
  await page.getByRole('button', { name: '预览并重新解析' }).click()
  const preview = page.getByRole('dialog', { name: '确认重新解析' })
  await expect(preview).toBeVisible()
  await preview.getByRole('button', { name: '取消' }).click()
  await expect(page.getByRole('region', { name: '结构化简历' }).getByText('星河科技｜工程师')).toBeVisible()
  await page.goto('/results')
  await expect(page.getByText('版本：替换版本').first()).toBeVisible()
  let count = await page.evaluate(async () => ((await (await fetch('/api/results')).json()) as { records: unknown[] }).records.length)
  expect(count).toBe(1)

  // 确认：替换成功，记录仍归属本版本
  await page.goto('/')
  await page.getByLabel('原始简历文本').fill('## 工作经历\n新公司｜产品经理\n- 全新的经历')
  await page.getByRole('button', { name: '预览并重新解析' }).click()
  await page.getByRole('dialog', { name: '确认重新解析' }).getByRole('button', { name: '确认重新解析' }).click()
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue(/新公司｜产品经理/)
  await page.goto('/results')
  await expect(page.getByText('版本：替换版本').first()).toBeVisible()
  count = await page.evaluate(async () => ((await (await fetch('/api/results')).json()) as { records: unknown[] }).records.length)
  expect(count).toBe(1)
})

controlledModelTest('清空后导入 Markdown 同样先填写版本名称，成功后创建并选中', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await page.goto('/')
  await page.evaluate(() => fetch('/api/clear-all', { method: 'DELETE' }))
  await page.reload()

  await page
    .getByLabel('选择 Markdown 文件')
    .setInputFiles({ name: 'fresh.md', mimeType: 'text/markdown', buffer: Buffer.from('## 教育经历\n导入大学｜计算机科学') })

  const dialog = page.getByRole('dialog', { name: '先填写版本名称', exact: true })
  await expect(dialog).toBeVisible()
  await dialog.getByTestId('first-version-name').fill('导入版本')
  await dialog.getByTestId('confirm-first-version').click()
  await expect(dialog).toBeHidden()

  await expect(page.getByLabel('原始简历文本')).toHaveValue(/导入大学｜计算机科学/)
  await expect(page.getByTestId('versions-button')).toContainText('当前版本：导入版本')
  const versions = await page.evaluate(async () => ((await (await fetch('/api/resume-versions')).json()) as { versions: unknown[] }).versions.length)
  expect(versions).toBe(1)
})
