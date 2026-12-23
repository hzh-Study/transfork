import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT } from './helpers'

// V2 工单 05：从简历提取档案候选的用户旅程（真实 FastAPI/MySQL；纯本地提取，无需模型服务）。
// mock-api 不模拟职业档案端点，按约定显式 skip，不静默降低断言。
// 断言覆盖：发起提取按六类分组展示候选、编辑候选字段后确认落为待确认条目、
// 放弃候选不产生条目、未识别内容只作候选正文且确认后为草稿（不自动已核实）、
// 未确认候选不进入档案条目列表。

const MOCK_SKIP = 'mock-api 不模拟档案提取旅程，需要真实后端'

test.describe.configure({ timeout: FILE_WALL_TIMEOUT })

const RAW_EXTRACT = [
  '## 教育经历',
  '',
  '星河大学 计算机科学与技术 2018.09-2022.06',
  '',
  '## 工作经历',
  '',
  '星河科技｜后端工程师',
  '- 2021.03-2023.06 负责服务开发',
  '',
  '银河科技｜后端工程师',
  '- 2023.09-2025.01 负责平台重构',
  '',
  '## 技能清单',
  '',
  'Python、SQL',
  '',
  '## 自我评价',
  '',
  '行业资深工程师',
  '',
  '## 证书',
  '',
  'PMP项目管理资格认证2023',
].join('\n')

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** 播种直连后端（isolated 走 API_PROXY_TARGET），避开页面上下文与 vite 代理的时序耦合。 */
function seedUrl(path: string): string {
  return `${process.env.API_PROXY_TARGET ?? ''}${path}`
}

/** 清空全部数据并建立已解析版本；页面就绪以提取按钮出现为锚点。 */
async function resetToVersion(request: APIRequestContext, page: Page, name: string, rawText: string) {
  const errors: string[] = []
  for (let attempt = 0; attempt < 5; attempt += 1) {
    try {
      const clear = await request.delete(seedUrl('/api/clear-all'))
      if (!clear.ok()) throw new Error(`clear-all HTTP ${clear.status()}: ${(await clear.text()).slice(0, 160)}`)
      const put = await request.put(seedUrl('/api/resume/current'), {
        data: { raw_text: rawText, version_name: name },
      })
      if (!put.ok()) throw new Error(`PUT /resume/current HTTP ${put.status()}: ${(await put.text()).slice(0, 160)}`)
      const check = await request.get(seedUrl('/api/resume/current'))
      if (!check.ok())
        throw new Error(`GET /resume/current HTTP ${check.status()}: ${(await check.text()).slice(0, 160)}`)
      const body = (await check.json()) as { resume: { parseStatus?: string } | null }
      if (!body.resume || body.resume.parseStatus !== 'parsed') {
        throw new Error(`播种后简历不可用: parseStatus=${body.resume?.parseStatus ?? 'null'}`)
      }
      await openCareerPage(page)
      return
    } catch (cause) {
      const detail = cause instanceof Error ? cause.message : String(cause)
      errors.push(`attempt ${attempt + 1}: ${detail}`)
      if (attempt === 4)
        throw new Error(`初始化测试简历版本失败（多次重试后仍不可用）: ${errors.join(' | ')}`, { cause })
      await sleep(500)
    }
  }
}

async function openCareerPage(page: Page): Promise<void> {
  // 就绪锚点 = 提取按钮出现（真实前置）：按钮出现即候选批次加载完成
  let lastError: unknown
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await page.goto('/career-profile', { waitUntil: 'commit' })
      await expect(page.getByTestId('career-extract-button')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
      return
    } catch (cause) {
      lastError = cause
    }
  }
  throw lastError instanceof Error ? lastError : new Error(String(lastError))
}

test.describe('从简历提取档案候选', () => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  test('提取分组、编辑确认、放弃与未识别内容草稿路径', async ({ page, request }) => {
    await resetToVersion(request, page, '提取旅程', RAW_EXTRACT)

    // 发起本地提取：候选按六类分组 + 未归类展示
    await page.getByTestId('career-extract-button').click()
    await expect(page.getByTestId('career-candidates-panel')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    // 教育 1 + 工作 2 + 技能 1 + 自我评价(未归类) 1 + 证书段落(未归类) 1 = 6
    await expect(page.getByTestId('career-candidate-count')).toHaveText('6')
    await expect(page.getByTestId('candidate-group-label-work_experience')).toContainText('工作经历（2）')
    await expect(page.getByTestId('candidate-group-label-education')).toContainText('教育培训（1）')
    await expect(page.getByTestId('candidate-group-label-skill')).toContainText('技能（1）')
    await expect(page.getByTestId('candidate-group-label-unclassified')).toContainText('未归类（2）')

    // 编辑工作经历候选标题（PATCH 落库）后确认 → 落为待确认条目，退出候选批次
    const workGroup = page.getByTestId('candidate-group-work_experience')
    const workTitle = workGroup.locator('[data-testid^="candidate-title-"]').first()
    const workId = (await workTitle.getAttribute('data-testid'))!.replace('candidate-title-', '')
    const patchPromise = page.waitForResponse(
      (r) => r.url().includes(`/api/career-profile/candidates/${workId}`) && r.request().method() === 'PATCH',
    )
    await workTitle.fill('资深后端工程师')
    await workTitle.press('Tab')
    expect((await patchPromise).ok()).toBeTruthy()
    await page.getByTestId(`candidate-confirm-${workId}`).click()

    await expect(page.getByTestId('career-candidate-count')).toHaveText('5', { timeout: NETWORK_ASSERT_TIMEOUT })
    const entryTitle = page.locator('[data-testid^="career-entry-title-"]', { hasText: '资深后端工程师' }).first()
    await expect(entryTitle).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    const entryId = (await entryTitle.getAttribute('data-testid'))!.replace('career-entry-title-', '')
    await expect(page.getByTestId(`career-entry-status-${entryId}`)).toHaveText('待确认')
    // 未到已核实 → 不可供生成选择
    await expect(page.getByTestId(`career-entry-selectable-${entryId}`)).toHaveCount(0)

    // 放弃技能候选：不产生档案条目，候选批次减一
    const skillGroup = page.getByTestId('candidate-group-skill')
    const skillTitle = skillGroup.locator('[data-testid^="candidate-title-"]').first()
    const skillId = (await skillTitle.getAttribute('data-testid'))!.replace('candidate-title-', '')
    await page.getByTestId(`candidate-discard-${skillId}`).click()
    await expect(page.getByTestId('career-candidate-count')).toHaveText('4', { timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(page.getByTestId('candidate-group-skill')).toHaveCount(0)
    await expect(page.getByTestId('career-status-message')).toContainText('候选已放弃')

    // 未识别内容（证书段落）只作候选正文：先指定主类型，确认后落为草稿（不自动已核实）
    // 注意：不能用「证书」过滤——每个候选的类型下拉里都有同名 option；用来源片段首行定位
    const unclassified = page.getByTestId('candidate-group-unclassified')
    const rawItem = unclassified.locator('li').filter({ hasText: '## 证书' }).first()
    const rawId = (await rawItem.getAttribute('data-testid'))!.replace('candidate-item-', '')
    // 未指定主类型时确认按钮禁用
    await expect(page.getByTestId(`candidate-confirm-${rawId}`)).toBeDisabled()
    const typeSelect = rawItem.locator('select')
    const typePatchPromise = page.waitForResponse(
      (r) => r.url().includes(`/api/career-profile/candidates/${rawId}`) && r.request().method() === 'PATCH',
    )
    await typeSelect.selectOption('certificate')
    expect((await typePatchPromise).ok()).toBeTruthy()
    await page.getByTestId(`candidate-confirm-${rawId}`).click()

    await expect(page.getByTestId('career-candidate-count')).toHaveText('3', { timeout: NETWORK_ASSERT_TIMEOUT })
    const certType = page.locator('[data-testid^="career-entry-type-"]', { hasText: '证书' }).first()
    await expect(certType).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    const certId = (await certType.getAttribute('data-testid'))!.replace('career-entry-type-', '')
    await expect(page.getByTestId(`career-entry-status-${certId}`)).toHaveText('草稿')
    await expect(page.getByTestId(`career-entry-selectable-${certId}`)).toHaveCount(0)

    // 只有确认过的 2 条成为档案条目；放弃与未确认的候选都不在列表里
    await expect(page.getByTestId('career-count')).toContainText('共 2 条')
    await expect(page.locator('[data-testid^="career-entry-title-"]')).toHaveCount(2)
  })
})
