import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT } from './helpers'

// V2 工单 07：本地风险与合规检测的用户旅程（真实 FastAPI/MySQL；纯本地检测，无需模型服务）。
// mock-api 不模拟风险检测语义，按约定显式 skip，不静默降低断言。
// 断言覆盖：发起本地检测生成记录、六类问题的证据与位置、无法判断不计入等级、
// 用户处理状态（已核实/忽略 + 备注，状态是用户决定）、跳转简历条目、
// 记录单条确认删除。

const MOCK_SKIP = 'mock-api 不模拟风险检测旅程，需要真实后端'

// 宿主停顿（Defender/目录扫描）与 vite 冷变换会让默认预算耗尽；
// 文件墙取各断言预算之和的上界（见 helpers.ts 常量注释），断言语义不变。
test.describe.configure({ timeout: FILE_WALL_TIMEOUT })

// 教育结束只有年份（2020）→ 与 2021.03 开始的工作之间空档无法可靠判断；
// 手机/邮箱（低）、已婚已育与顶级/提升150% 覆盖其余类别。
const RAW_RISK = [
  '## 个人信息',
  '',
  '张三｜13800000000｜zhangsan@example.com｜已婚已育',
  '',
  '## 教育经历',
  '',
  '星河大学 计算机科学与技术 2018-2020',
  '',
  '## 工作经历',
  '',
  '星河科技｜后端工程师',
  '- 2021.03-2023.06 负责服务开发',
  '',
  '银河科技｜后端工程师',
  '- 2023.09-2025.01 负责平台重构',
  '',
  '## 自我评价',
  '',
  '行业顶级专家，带领团队实现业绩提升150%',
].join('\n')

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** 播种直连后端（isolated 走 API_PROXY_TARGET），避开页面上下文与 vite 代理的时序耦合。 */
function seedUrl(path: string): string {
  return `${process.env.API_PROXY_TARGET ?? ''}${path}`
}

/**
 * 清空全部数据并建立带时间线问题的版本（一次检测所需的结构化简历）。
 * 播种走 APIRequestContext（不依赖页面执行上下文）；页面就绪由
 * 「开始风险检测」按钮出现保证（其所在区块 v-if="!store.loading"）。
 */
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
      await openRiskPage(page)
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

async function openRiskPage(page: Page): Promise<void> {
  // 就绪锚点 = 检测按钮出现（真实前置）：按钮出现即 store.load 已完成。
  // commit 导航后模块变换/首 GET 在套件负载或宿主停顿下可能停滞：锚点超时
  // 则整页重导航（新文档、新请求），最多3次。
  let lastError: unknown
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await page.goto('/risk', { waitUntil: 'commit' })
      await expect(page.getByTestId('start-risk-check')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
      return
    } catch (cause) {
      lastError = cause
    }
  }
  throw lastError instanceof Error ? lastError : new Error(String(lastError))
}

async function runDetection(page: Page) {
  await openRiskPage(page)
  const button = page.getByTestId('start-risk-check')
  await expect(button).toBeEnabled({ timeout: NETWORK_ASSERT_TIMEOUT })
  await button.click({ timeout: NETWORK_ASSERT_TIMEOUT })
  // 检测 POST 走 vite 代理：套件负载下慢响应可达30s+（叠加宿主停顿）；
  // 检测 POST 非幂等，引用 NETWORK_ASSERT_TIMEOUT 等足而不是重发。
  await expect(page.getByTestId('risk-status')).toContainText('检测完成', { timeout: NETWORK_ASSERT_TIMEOUT })
}

test('检测旅程：本地六类问题、证据位置、无法判断与规则版本', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(request, page, '风险检测旅程', RAW_RISK)
  await runDetection(page)

  // 规则版本与等级合计：无法判断单独计数，不进高/中/低
  await expect(page.getByTestId('risk-rule-version')).toContainText('risk-rules-1')
  const totals = page.getByTestId('risk-level-totals')
  await expect(totals).toContainText('高 0')
  await expect(totals).toContainText('中 2')
  await expect(totals).toContainText('低 3')
  await expect(page.getByTestId('risk-undecidable-count')).toContainText('无法判断 1')
  await expect(page.getByText('无法判断不计入高/中/低数量，也不代表通过或失败')).toBeVisible()

  // 时间断层：年份精度空档 → 无法判断及原因（不冒充通过）
  const gapFinding = page.locator('[data-testid^="risk-finding-"]').filter({ hasText: '时间断层' })
  await expect(gapFinding).toContainText('无法判断')
  await expect(gapFinding).toContainText('2020')
  await expect(gapFinding).toContainText('2021.03')
  await expect(gapFinding).toContainText('适用限制')
  await expect(gapFinding.locator('[data-testid^="risk-undecidable-reason-"]')).toBeVisible()

  // 敏感信息：手机号证据可见，且仅低风险披露提示
  const sensitive = page.locator('[data-testid^="risk-finding-"]').filter({ hasText: '敏感信息' }).filter({ hasText: '13800000000' })
  await expect(sensitive).toHaveCount(1)
  await expect(sensitive).toContainText('低')
  await expect(sensitive).toContainText('仅提示潜在披露风险')

  // 疑似夸大与缺乏佐证的证据
  const exagg = page.locator('[data-testid^="risk-finding-"]').filter({ hasText: '疑似夸大' })
  await expect(exagg).toContainText('顶级')
  const lacking = page.locator('[data-testid^="risk-finding-"]').filter({ hasText: '缺乏佐证' })
  await expect(lacking).toContainText('150%')

  // 检测不自动修改简历；可跳转到简历对应条目（普通编辑流程）
  await gapFinding.getByRole('button', { name: '去简历对应条目修改' }).click()
  await expect(page).toHaveURL(/\/\?section=work_experience&entry=0/, { timeout: NETWORK_ASSERT_TIMEOUT })
})

test('处理状态：已核实与忽略可标记并附备注，状态是用户决定', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(request, page, '风险状态旅程', RAW_RISK)
  await runDetection(page)

  // 疑似夸大 → 已核实
  const exagg = page.locator('[data-testid^="risk-finding-"]').filter({ hasText: '疑似夸大' })
  const exaggId = (await exagg.getAttribute('data-testid'))!.replace('risk-finding-', '')
  await exagg.getByRole('button', { name: '已核实' }).click()
  await expect(page.getByTestId('risk-status')).toContainText('已标记「已核实」', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId('risk-status')).toContainText('不代表系统确认问题真实性')
  await expect(page.getByTestId(`risk-state-${exaggId}`)).toHaveText('已核实')

  // 附备注（input 的值不在 innerText 里，断言控件值——来自服务端持久化后的响应）
  await page.getByTestId(`risk-note-${exaggId}`).fill('已对照社保记录核对')
  await page.getByTestId(`risk-note-save-${exaggId}`).click()
  await expect(page.getByTestId('risk-status')).toContainText('备注已保存', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId(`risk-note-${exaggId}`)).toHaveValue('已对照社保记录核对')

  // 手机号 → 忽略（低风险披露提示由用户自行决定）
  const sensitive = page.locator('[data-testid^="risk-finding-"]').filter({ hasText: '13800000000' })
  const sensitiveId = (await sensitive.getAttribute('data-testid'))!.replace('risk-finding-', '')
  await sensitive.getByRole('button', { name: '忽略' }).click()
  await expect(page.getByTestId('risk-status')).toContainText('已标记「忽略」', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId(`risk-state-${sensitiveId}`)).toHaveText('忽略')

  // 再点同一状态 = 清除；原始检测证据不被状态改写
  await exagg.getByRole('button', { name: '已核实' }).click()
  await expect(page.getByTestId('risk-status')).toContainText('已清除该条的处理状态', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(page.getByTestId(`risk-state-${exaggId}`)).toHaveText('未处理')
  await expect(exagg).toContainText('顶级')
})

test('记录删除：单条确认删除连同快照不可恢复', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(request, page, '风险删除旅程', RAW_RISK)
  await runDetection(page)

  const items = page.getByTestId('risk-record-item')
  await expect(items).toHaveCount(1)

  // 单条删除需确认：先弹确认框，取消不删，确认后不可恢复
  await items.first().getByRole('button', { name: '删除' }).click()
  const deleteDialog = page.locator('[role="dialog"]').filter({ hasText: '永久删除风险检测记录' })
  await expect(deleteDialog).toBeVisible()
  await expect(deleteDialog).toContainText('输入快照')
  await deleteDialog.getByRole('button', { name: '取消' }).click()
  await expect(items).toHaveCount(1)

  await items.first().getByRole('button', { name: '删除' }).click()
  await deleteDialog.getByRole('button', { name: '确认删除' }).click()
  await expect(page.getByTestId('risk-status')).toContainText('无法恢复', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(items).toHaveCount(0)
  await expect(page.getByText('尚无风险检测记录')).toBeVisible()
})
