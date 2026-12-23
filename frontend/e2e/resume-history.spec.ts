import { expect, test, type Page } from '@playwright/test'
import { NETWORK_ASSERT_TIMEOUT } from './helpers'

// V1 工单 03：结构化简历修改历史用户旅程（真实 FastAPI/MySQL）。
// mock 模式不模拟修改历史语义，按约定显式 skip，不静默降低断言。
// 网络硬化：vite 代理偶发请求失败/挂起，页面内 fetch 均带 Abort 超时并有限重试，
// 历史对话框加载失败时关闭重开以重新拉取。

const MOCK_SKIP = 'mock-api 不模拟修改历史旅程，需要真实后端'

const RAW_BASE = [
  '## 工作经历',
  '星河科技｜工程师',
  '- 负责服务开发',
  '',
  '## 技能清单',
  'Python',
].join('\n')

const RAW_REPARSED = [
  '## 工作经历',
  '新星科技｜产品经理',
  '- 负责产品规划',
  '',
  '## 技能清单',
  'Python、SQL',
].join('\n')

const ENTRY_EDIT_1 = '新河科技｜资深工程师\n- 负责服务开发与架构'
const ENTRY_EDIT_3 = '冲突公司｜工程师\n- 冲突编辑'

function historyDialog(page: Page) {
  return page.getByRole('dialog', { name: '修改历史', exact: true })
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** 清空全部数据后建立一份带内容的版本（产生基线修改历史），并重新加载页面。 */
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

/** 当前选中版本的修改历史条数；fetch 带超时并重试，避免瞬时挂起吞掉测试预算。 */
async function historyCount(page: Page): Promise<number> {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      return await page.evaluate(async () => {
        const controller = new AbortController()
        const timer = setTimeout(() => controller.abort(), 5000)
        try {
          const response = await fetch('/api/resume/current/history', { signal: controller.signal })
          if (!response.ok) throw new Error(`HTTP ${response.status}`)
          const payload = (await response.json()) as { history: unknown[] }
          if (!Array.isArray(payload.history)) throw new Error('修改历史响应格式不正确')
          return payload.history.length
        } finally {
          clearTimeout(timer)
        }
      })
    } catch {
      if (attempt === 2) throw new Error('读取修改历史失败（多次重试后仍不可用）')
      await sleep(400)
    }
  }
  throw new Error('unreachable')
}

/**
 * 编辑工作经历条目并等到自动保存完成（250ms 防抖 → 保存中… → 已保存）。
 * 瞬时保存失败会落到「未保存」；再次编辑重新触发防抖保存，最多 3 次。
 */
async function fillEntryExpectSaved(page: Page, value: string) {
  const entry = page.getByRole('textbox', { name: '工作经历条目 1' })
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await entry.fill(value)
    await expect(page.getByText('保存中…', { exact: true })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    try {
      await expect(page.getByText('已保存', { exact: true })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
      return
    } catch (cause) {
      const unsaved = await page
        .getByText('未保存', { exact: true })
        .isVisible()
        .catch(() => false)
      if (!unsaved) throw cause
      // 瞬时保存失败：再次输入以重新触发防抖自动保存
    }
  }
  throw new Error('结构化编辑自动保存多次失败')
}

/** 打开修改历史并等到列表出现；加载失败（瞬时网络错误）时关闭重开，最多 3 次。 */
async function openHistoryDialog(page: Page) {
  const dialog = historyDialog(page)
  for (let attempt = 0; attempt < 3; attempt += 1) {
    if (!(await dialog.isVisible().catch(() => false))) {
      await page.getByTestId('history-button').click()
    }
    await expect(dialog).toBeVisible()
    try {
      await expect(dialog.getByRole('listitem').first()).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
      return
    } catch (cause) {
      if (attempt === 2) throw cause
      await dialog.getByRole('button', { name: '关闭' }).click()
      await expect(dialog).toBeHidden()
      await sleep(300)
    }
  }
}

/** 断言对话框内历史条数；不符则关闭重开（重新拉取）后再断言一次。 */
async function expectDialogHistoryCount(page: Page, expected: number) {
  const dialog = historyDialog(page)
  try {
    await expect(dialog.getByRole('listitem')).toHaveCount(expected, { timeout: NETWORK_ASSERT_TIMEOUT })
  } catch {
    await dialog.getByRole('button', { name: '关闭' }).click()
    await expect(dialog).toBeHidden()
    await openHistoryDialog(page)
    await expect(dialog.getByRole('listitem')).toHaveCount(expected)
  }
}

test('手动编辑生成修改历史，可查看完整状态并恢复；恢复不改原文且再记一条历史', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '历史版本', RAW_BASE)
  // 首次保存即有基线历史
  expect(await historyCount(page)).toBe(1)

  // 手动结构化编辑（250ms 防抖自动保存）
  await fillEntryExpectSaved(page, ENTRY_EDIT_1)
  expect(await historyCount(page)).toBe(2)

  // 打开修改历史：列表展示时间 + 变更摘要，最新为手动编辑
  await openHistoryDialog(page)
  const dialog = historyDialog(page)
  await expectDialogHistoryCount(page, 2)
  const items = dialog.getByRole('listitem')
  await expect(items.first()).toContainText('手动编辑结构化简历')
  await expect(items.first()).toContainText('保存时间：')

  // 查看完整状态：展示保存后的完整结构化内容（非仅差异）
  await items.first().getByRole('button', { name: '查看完整状态' }).click()
  const detail = page.getByTestId('history-detail')
  await expect(detail).toContainText('新河科技｜资深工程师')
  await expect(detail).toContainText('Python')

  // 返回列表，查看基线状态并恢复
  await page.getByTestId('history-back').click()
  const baseline = dialog.getByRole('listitem').filter({ hasText: '首次保存并解析结构化内容' })
  await baseline.getByRole('button', { name: '查看完整状态' }).click()
  await expect(detail).toContainText('星河科技｜工程师')

  await page.getByTestId('restore-history').click()
  await page.getByTestId('confirm-restore-history').click()
  await expect(dialog.getByText('已恢复选定历史状态')).toBeVisible()

  // 结构化内容回到基线（基线解析将列表符规范为 •）；原始简历文本不被修改
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue('星河科技｜工程师\n• 负责服务开发')
  await expect(page.getByLabel('原始简历文本')).toHaveValue(RAW_BASE)

  // 恢复本身新增一条历史，可再次恢复
  await expectDialogHistoryCount(page, 3)
  await expect(dialog.getByRole('listitem').first()).toContainText('恢复历史状态')
  expect(await historyCount(page)).toBe(3)
})

test('原文单独编辑不生成历史；确认重解析生成历史；管理元数据不进历史', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '原文区分版本', RAW_BASE)
  const initial = await historyCount(page)

  // 原文单独编辑：预览时先保存原文（结构过期），取消确认 → 结构未写入，无新历史
  await page.getByLabel('原始简历文本').fill(RAW_REPARSED)
  await page.getByRole('button', { name: '预览并重新解析' }).click()
  const preview = page.getByRole('dialog', { name: '确认重新解析' })
  await expect(preview).toBeVisible()
  await preview.getByRole('button', { name: '取消' }).click()
  expect(await historyCount(page)).toBe(initial)
  await expect(page.getByText('原始简历文本已修改。当前结构化内容已过期')).toBeVisible()

  // 确认重解析替换结构化内容 → 生成一条历史
  await page.getByRole('button', { name: '预览并重新解析' }).click()
  await page.getByRole('dialog', { name: '确认重新解析' }).getByRole('button', { name: '确认重新解析' }).click()
  await expect(page.getByRole('textbox', { name: '工作经历条目 1' })).toHaveValue(/新星科技｜产品经理/)
  expect(await historyCount(page)).toBe(initial + 1)

  // 管理元数据编辑（版本名称）不进入修改历史
  await page.evaluate(async () => {
    const list = (await (await fetch('/api/resume-versions')).json()) as { versions: Array<{ id: number }> }
    await fetch(`/api/resume-versions/${list.versions[0].id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '改名后的版本', industry: '互联网' }),
    })
  })
  expect(await historyCount(page)).toBe(initial + 1)

  await openHistoryDialog(page)
  await expect(historyDialog(page).getByRole('listitem').first()).toContainText('确认重解析替换结构化内容')
})

test('并发恢复版本冲突返回 409；删除版本前影响预览显示修改历史条目数', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '冲突版本', RAW_BASE)
  await fillEntryExpectSaved(page, ENTRY_EDIT_3)

  const before = await historyCount(page)
  // 携带过期结构版本恢复 → 乐观锁 409，且不产生新历史（fetch 带超时并重试）
  let status = 0
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      status = await page.evaluate(async () => {
        const controller = new AbortController()
        const timer = setTimeout(() => controller.abort(), 8000)
        try {
          const resume = (await (
            await fetch('/api/resume/current', { signal: controller.signal })
          ).json()).resume as { rawRevision: number; structureRevision: number }
          const history = (await (
            await fetch('/api/resume/current/history', { signal: controller.signal })
          ).json()) as { history: Array<{ id: number }> }
          const target = history.history[history.history.length - 1]
          const response = await fetch(`/api/resume/current/history/${target.id}/restore`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              raw_revision: resume.rawRevision,
              structure_revision: resume.structureRevision - 1,
            }),
            signal: controller.signal,
          })
          return response.status
        } finally {
          clearTimeout(timer)
        }
      })
      break
    } catch {
      if (attempt === 2) throw new Error('并发恢复冲突请求失败（多次重试后仍不可用）')
      await sleep(400)
    }
  }
  expect(status).toBe(409)
  expect(await historyCount(page)).toBe(before)

  // 删除影响预览包含修改历史条目数
  await page.getByRole('button', { name: '删除当前简历' }).click()
  const impact = page.getByRole('dialog', { name: '确认操作' })
  await expect(impact).toContainText(`修改历史：${before} 条`)
  await impact.getByRole('button', { name: '取消' }).click()
})
