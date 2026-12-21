import { expect, test, type Page } from '@playwright/test'

// V1 工单 02：比较简历版本用户旅程（真实 FastAPI/MySQL）。
// mock 模式不模拟比较语义，按约定显式 skip，不静默降低断言。
// 本 spec 只断言用户可见结果，不依赖内部表结构。

const MOCK_SKIP = 'mock-api 不模拟简历版本比较旅程，需要真实后端'

const RAW_CURRENT = [
  '## 工作经历',
  '',
  '星河科技｜工程师',
  '- 负责服务开发',
  '',
  '旧公司｜实习生',
  '- 维护旧系统',
  '',
  '第一大学｜志愿者',
  '- 组织校园活动',
  '',
  '## 技能清单',
  '',
  'Python',
].join('\n')

const RAW_OTHER = [
  '## 工作经历',
  '',
  '星河科技｜工程师',
  '- 负责服务开发',
  '',
  '旧公司｜实习生',
  '- 负责核心系统维护',
  '',
  '某某协会｜部长',
  '- 策划招新工作',
  '',
  '## 技能清单',
  '',
  'Python、FastAPI',
].join('\n')

function versionsDialog(page: Page) {
  return page.getByRole('dialog', { name: '简历版本', exact: true })
}

function compareDialog(page: Page) {
  return page.getByRole('dialog', { name: '比较简历版本', exact: true })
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

/** 建立两个有内容的独立版本，并把选中切回「当前版本」。 */
async function seedTwoVersions(page: Page) {
  await resetToVersion(page, '当前版本', RAW_CURRENT)
  await page.evaluate(async (raw) => {
    await fetch('/api/resume-versions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: '对照版本' }),
    })
    await fetch('/api/resume/current', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ raw_text: raw }),
    })
    const list = (await (await fetch('/api/resume-versions')).json()) as {
      versions: Array<{ id: number; name: string }>
    }
    const base = list.versions.find((version) => version.name === '当前版本')
    if (!base) throw new Error('未找到当前版本')
    await fetch(`/api/resume-versions/${base.id}/select`, { method: 'POST' })
  }, RAW_OTHER)
  await page.reload()
}

async function openCompareForOther(page: Page) {
  await openVersions(page)
  await versionsDialog(page)
    .getByRole('listitem')
    .filter({ hasText: '对照版本' })
    .getByRole('button', { name: '比较对照版本', exact: true })
    .click()
  await expect(compareDialog(page)).toBeVisible()
}

test('比较两个独立版本：条目新增/删除/修改、原文差异，只读且不给 AI 评分', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await seedTwoVersions(page)

  // 打开比较前快照：比较必须只读
  const before = await page.evaluate(async () => {
    const versions = await (await fetch('/api/resume-versions')).json()
    const resume = await (await fetch('/api/resume/current')).json()
    return JSON.stringify({ versions, resume })
  })

  await openCompareForOther(page)
  const dialog = compareDialog(page)

  // 双方摘要
  await expect(dialog.getByTestId('compare-base-panel')).toContainText('当前版本：当前版本')
  await expect(dialog.getByTestId('compare-other-panel')).toContainText('对照版本：对照版本')
  await expect(dialog.getByTestId('compare-base-panel').getByText('已过期')).toHaveCount(0)
  await expect(dialog.getByTestId('compare-other-panel').getByText('已过期')).toHaveCount(0)

  // 模块/条目差异：新增、删除、修改都以用户可见文本呈现
  const work = dialog.getByTestId('compare-module-work_experience')
  await expect(work).toBeVisible()
  const added = work.getByTestId('compare-entry-added')
  await expect(added).toBeVisible()
  await expect(added).toContainText('某某协会｜部长')
  await expect(added).toContainText('—') // 当前版本一侧为空占位
  const removed = work.getByTestId('compare-entry-removed')
  await expect(removed).toBeVisible()
  await expect(removed).toContainText('第一大学｜志愿者')
  const modified = work.getByTestId('compare-entry-modified')
  await expect(modified).toBeVisible()
  await expect(modified).toContainText('维护旧系统')
  await expect(modified).toContainText('负责核心系统维护')

  const skills = dialog.getByTestId('compare-module-skills')
  await expect(skills).toContainText('Python、FastAPI')

  // 原始简历文本差异（行级）
  const rawDelete = dialog.getByTestId('compare-raw-delete')
  await expect(rawDelete.first()).toBeVisible()
  await expect(rawDelete.filter({ hasText: '第一大学｜志愿者' })).toHaveCount(1)
  const rawInsert = dialog.getByTestId('compare-raw-insert')
  await expect(rawInsert.first()).toBeVisible()
  await expect(rawInsert.filter({ hasText: '某某协会｜部长' })).toHaveCount(1)

  // 不以 AI 分数判断优劣
  const dialogText = await dialog.innerText()
  expect(dialogText).not.toMatch(/评分|得分|更优|更好/)

  // 比较只读：版本与当前简历快照逐字节不变
  const after = await page.evaluate(async () => {
    const versions = await (await fetch('/api/resume-versions')).json()
    const resume = await (await fetch('/api/resume/current')).json()
    return JSON.stringify({ versions, resume })
  })
  expect(after).toBe(before)

  // 从差异回到对应版本查看内容：对照版本 → 切换并进入简历页
  await dialog.getByTestId('compare-other-panel').getByRole('button', { name: '查看对照版本内容' }).click()
  await expect(compareDialog(page)).toBeHidden()
  await expect(versionsDialog(page)).toBeHidden()
  await expect(page.getByTestId('versions-button')).toContainText('当前版本：对照版本')
  // exact：页面上另有比较对话框里的 aria-label="原始简历文本差异" 区块（关闭后仍在 DOM）
  await expect(page.getByLabel('原始简历文本', { exact: true })).toHaveValue(/某某协会｜部长/)
})

test('过期结构化内容参与只读比较，并在比较双方显著标记已过期', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await seedTwoVersions(page)

  // 双方先后修改原始文本 → 结构化内容过期
  await page.evaluate(
    async ({ current, other }) => {
      const list = (await (await fetch('/api/resume-versions')).json()) as {
        versions: Array<{ id: number; name: string }>
      }
      const base = list.versions.find((version) => version.name === '当前版本')
      const target = list.versions.find((version) => version.name === '对照版本')
      if (!base || !target) throw new Error('未找到种子版本')
      await fetch(`/api/resume-versions/${base.id}/select`, { method: 'POST' })
      await fetch('/api/resume/current/source', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ raw_text: current + '\n当前追加的原文行' }),
      })
      await fetch(`/api/resume-versions/${target.id}/select`, { method: 'POST' })
      await fetch('/api/resume/current/source', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ raw_text: other + '\n对照追加的原文行' }),
      })
      await fetch(`/api/resume-versions/${base.id}/select`, { method: 'POST' })
    },
    { current: RAW_CURRENT, other: RAW_OTHER },
  )
  await page.reload()

  await openCompareForOther(page)
  const dialog = compareDialog(page)

  // 比较双方显著标记「已过期」
  await expect(dialog.getByTestId('compare-base-panel').getByText('已过期')).toBeVisible()
  await expect(dialog.getByTestId('compare-other-panel').getByText('已过期')).toBeVisible()

  // 过期结构化内容仍完整参与比较
  const work = dialog.getByTestId('compare-module-work_experience')
  await expect(work).toBeVisible()
  await expect(work.getByTestId('compare-entry-added')).toContainText('某某协会｜部长')
  await expect(work.getByTestId('compare-entry-removed')).toContainText('第一大学｜志愿者')
  await expect(dialog.getByTestId('compare-raw-insert').filter({ hasText: '当前追加的原文行' })).toHaveCount(0)
  await expect(dialog.getByTestId('compare-raw-delete').filter({ hasText: '当前追加的原文行' })).toHaveCount(1)
  await expect(dialog.getByTestId('compare-raw-insert').filter({ hasText: '对照追加的原文行' })).toHaveCount(1)
})

test('不能选择同一版本比较自身：选中版本不出现比较入口，API 拒绝', async ({ page }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await seedTwoVersions(page)
  await openVersions(page)
  const dialog = versionsDialog(page)

  // 当前选中版本的行没有比较按钮
  const selectedItem = dialog.getByRole('listitem').filter({ hasText: '当前版本' })
  await expect(selectedItem.getByRole('button', { name: '比较', exact: true })).toHaveCount(0)

  // 对照版本有比较入口
  const otherItem = dialog.getByRole('listitem').filter({ hasText: '对照版本' })
  await expect(otherItem.getByRole('button', { name: '比较对照版本', exact: true })).toBeVisible()

  // API 同样拒绝自身比较
  const status = await page.evaluate(async () => {
    const list = (await (await fetch('/api/resume-versions')).json()) as {
      selected_id: number | null
    }
    if (list.selected_id === null) throw new Error('没有当前选中版本')
    return fetch(`/api/resume-versions/${list.selected_id}/compare`).then((response) => response.status)
  })
  expect(status).toBe(422)
})
