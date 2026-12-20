import { expect, test, type Page } from '@playwright/test'

// V1 工单 03：结构化简历修改历史用户旅程（真实 FastAPI/MySQL）。
// mock 模式不模拟修改历史语义，按约定显式 skip，不静默降低断言。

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

function historyDialog(page: Page) {
  return page.getByRole('dialog', { name: '修改历史', exact: true })
}

/** 清空全部数据后建立一份带内容的版本（产生基线修改历史），并重新加载页面。 */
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
  await page.reload()
}

async function historyCount(page: Page): Promise<number> {
  return page.evaluate(async () => {
    const payload = (await (await fetch('/api/resume/current/history')).json()) as { history: unknown[] }
    return payload.history.length
  })
}

test('手动编辑生成修改历史，可查看完整状态并恢复；恢复不改原文且再记一条历史', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '历史版本', RAW_BASE)
  // 首次保存即有基线历史
  expect(await historyCount(page)).toBe(1)

  // 手动结构化编辑（250ms 防抖自动保存）
  await page.getByRole('textbox', { name: '工作经历条目 1' }).fill('新河科技｜资深工程师\n- 负责服务开发与架构')
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()
  expect(await historyCount(page)).toBe(2)

  // 打开修改历史：列表展示时间 + 变更摘要，最新为手动编辑
  await page.getByTestId('history-button').click()
  const dialog = historyDialog(page)
  await expect(dialog).toBeVisible()
  const items = dialog.getByRole('listitem')
  await expect(items).toHaveCount(2)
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
  await expect(dialog.getByRole('listitem')).toHaveCount(3)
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

  await page.getByTestId('history-button').click()
  await expect(historyDialog(page).getByRole('listitem').first()).toContainText('确认重解析替换结构化内容')
})

test('并发恢复版本冲突返回 409；删除版本前影响预览显示修改历史条目数', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(page, '冲突版本', RAW_BASE)
  await page.getByRole('textbox', { name: '工作经历条目 1' }).fill('冲突公司｜工程师\n- 冲突编辑')
  await expect(page.getByText('已保存', { exact: true })).toBeVisible()

  const before = await historyCount(page)
  // 携带过期结构版本恢复 → 乐观锁 409，且不产生新历史
  const status = await page.evaluate(async () => {
    const resume = (await (await fetch('/api/resume/current')).json()).resume as {
      rawRevision: number
      structureRevision: number
    }
    const history = (await (await fetch('/api/resume/current/history')).json()) as {
      history: Array<{ id: number }>
    }
    const target = history.history[history.history.length - 1]
    const response = await fetch(`/api/resume/current/history/${target.id}/restore`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        raw_revision: resume.rawRevision,
        structure_revision: resume.structureRevision - 1,
      }),
    })
    return response.status
  })
  expect(status).toBe(409)
  expect(await historyCount(page)).toBe(before)

  // 删除影响预览包含修改历史条目数
  await page.getByRole('button', { name: '删除当前简历' }).click()
  const impact = page.getByRole('dialog', { name: '确认操作' })
  await expect(impact).toContainText(`修改历史：${before} 条`)
  await impact.getByRole('button', { name: '取消' }).click()
})
