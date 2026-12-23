import { readFile } from 'node:fs/promises'
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT } from './helpers'

// V1 工单 11：ATS 文本检测的用户旅程（真实 FastAPI/MySQL；纯本地检测，无需模型服务）。
// mock-api 不模拟 ATS 检测与整改语义，按约定显式 skip，不静默降低断言。
// 断言覆盖：检测来源显示、四维评分与部分覆盖（版式维度无法检测）、
// 文本整改逐条确认写入 + 一条修改历史、记录时间倒序留存与单条确认删除、
// 单条记录 PDF 下载、内容变化后旧记录标记基于旧内容。

const MOCK_SKIP = 'mock-api 不模拟 ATS 检测旅程，需要真实后端'

// 检测完成断言的第三档（具名常量，见 docs/e2e.md 断言预算族）：检测 POST 非幂等
// 不可重发，套件负载下慢响应 round-6 实测可达 30s+，须等足 60s 而不是缩短重试。
const DETECT_DONE_TIMEOUT = 60_000

// 宿主停顿（Defender/目录扫描）与 vite 冷变换会让默认预算在导航/点击/检测响应
// 等待上耗尽；文件墙取各断言预算之和的上界（见 helpers.ts 常量注释），断言语义不变。
test.describe.configure({ timeout: FILE_WALL_TIMEOUT })

const RAW_MESSY = [
  '## 个人信息',
  '',
  '联系电话：138-0000-0000',
  '',
  '## 教育经历',
  '',
  '星河大学｜2018年9月-2022年6月',
  '',
  '## 工作经历',
  '',
  '星河科技｜资深工程师',
  '- 于2020/3-2021/5带队🚀',
  '',
  '## 技能清单',
  '',
  'Python、**FastAPI**',
].join('\n')

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** 播种直连后端（isolated 走 API_PROXY_TARGET），避开页面上下文与 vite 代理的时序耦合。 */
function seedUrl(path: string): string {
  return `${process.env.API_PROXY_TARGET ?? ''}${path}`
}

/**
 * 清空全部数据并建立带文本问题的版本（一次检测所需的结构化简历）。
 *
 * 播种走 APIRequestContext（不依赖页面执行上下文）：此前用 page.evaluate +
 * page.reload 播种，页面挂载期的 GET 若遇并发干扰500（MultipleResultsFound
 * 多选中版本），store.resume 恒为空导致检测按钮永久禁用、重试又因页面
 * 上下文失效而崩。现在：clear → put → GET 校验（含解析状态）全部经 API，
 * 每次重试重新播种，最后用页面「全文诊断」入口确认前端拿到的也是这份数据。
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
      const body = (await check.json()) as { resume: { parseStatus?: string; isStale?: boolean } | null }
      if (!body.resume || body.resume.parseStatus !== 'parsed') {
        throw new Error(`播种后简历不可用: parseStatus=${body.resume?.parseStatus ?? 'null'}`)
      }
      // commit 即返回：load 事件在宿主停顿/vite 变换期间可能拖过导航超时；
      // 页面就绪由后续「全文诊断」元素等待保证
      await page.goto('/', { waitUntil: 'commit' })
      // 解析成功信号：首页出现「全文诊断」入口（仅在已保存且解析成功时渲染）
      await expect(page.getByRole('button', { name: '全文诊断' })).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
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

async function historyCount(page: Page): Promise<number> {
  return page.evaluate(async () => {
    const resp = await fetch('/api/resume/current/history')
    if (!resp.ok) throw new Error(`history HTTP ${resp.status}`)
    return ((await resp.json()) as { history: unknown[] }).history.length
  })
}

async function currentResume(page: Page) {
  return page.evaluate(async () => {
    const resp = await fetch('/api/resume/current')
    if (!resp.ok) throw new Error(`resume HTTP ${resp.status}`)
    return (await resp.json()) as {
      resume: {
        structureRevision: number
        sections: Array<{ type: string; entries: string[] }>
      } | null
    }
  })
}

function sectionEntries(resume: NonNullable<Awaited<ReturnType<typeof currentResume>>['resume']>, type: string) {
  return resume.sections.find((s) => s.type === type)?.entries ?? []
}

async function openAtsPage(page: Page): Promise<void> {
  // 就绪锚点 = 检测按钮出现（真实前置）：其所在区块 v-if="!store.loading"，
  // 按钮出现即 store.load(GET /resume/current) 已完成——来源单选与检测按钮
  // 的可用性都以它为根。仅锚 h1 会在 store.load 仍挂起时误判就绪（按钮所在
  // 区块未渲染，toBeEnabled 报 element-not-found）。
  // commit 导航后模块变换/首 GET 在套件负载或宿主停顿下可能停滞：锚点超时
  // 则整页重导航（新文档、新请求），最多3次。
  let lastError: unknown
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      await page.goto('/ats', { waitUntil: 'commit' })
      await expect(page.getByTestId('start-ats-check')).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
      return
    } catch (cause) {
      lastError = cause
    }
  }
  throw lastError instanceof Error ? lastError : new Error(String(lastError))
}

async function runDetection(page: Page) {
  await openAtsPage(page)
  const button = page.getByTestId('start-ats-check')
  // store.load 已完成（锚点保证），等待 canDetect 条件（已保存+已解析+无草稿）
  await expect(button).toBeEnabled({ timeout: NETWORK_ASSERT_TIMEOUT })
  await button.click({ timeout: NETWORK_ASSERT_TIMEOUT })
  // 检测 POST 走 vite 代理：套件负载下慢响应可达30s+（叠加宿主停顿），
  // round-6 证据表明仍会到达——等足60s 而不是重发（检测 POST 非幂等，
  // 重发会重复建记录，与「每次主动检测一条记录」冲突）。
  await expect(page.getByTestId('ats-status')).toContainText('检测完成', { timeout: DETECT_DONE_TIMEOUT })
}

test('检测旅程：来源显示、四维评分、部分覆盖与版式维度无法检测', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(request, page, 'ATS 检测旅程', RAW_MESSY)
  await runDetection(page)

  // 来源逐次显式显示：纯文本来源，原始简历文本不是检测来源
  await expect(page.getByTestId('ats-source-label')).toContainText('当前结构化简历 + 未识别内容')
  await expect(page.getByTestId('ats-record-source')).toContainText('当前结构化简历 + 未识别内容')

  // 四维评分与总分：只对可检测维度取算术平均，不设通过线或等级
  await expect(page.getByTestId('ats-composite')).toContainText('总分：33.3')
  await expect(page.getByText('不设通过线或等级')).toBeVisible()
  await expect(page.getByTestId('ats-coverage')).toContainText('可检测维度 3/4')
  await expect(page.getByTestId('ats-coverage')).toContainText('可检测项 6/12')

  await expect(page.getByTestId('ats-dimension-format_standards')).toContainText('格式规范')
  await expect(page.getByTestId('ats-dimension-section_headings')).toContainText('章节标题')
  await expect(page.getByTestId('ats-dimension-font_layout')).toContainText('字体与布局')
  await expect(page.getByTestId('ats-dimension-special_elements')).toContainText('特殊元素')

  // 部分覆盖：字体与布局整体无法检测（不计零分、不视为通过），并给出修正说明
  const fontLayout = page.getByTestId('ats-dimension-font_layout')
  await expect(fontLayout).toContainText('无法检测')
  await expect(page.getByTestId('ats-item-font_layout-font_family')).toContainText('无法检测')
  await expect(page.getByTestId('ats-item-font_layout-font_family')).toContainText('修正说明')
  await expect(page.getByTestId('ats-item-special_elements-images')).toContainText('无法检测')

  // 逐项依据可见
  await expect(page.getByTestId('ats-item-format_standards-time_format')).toContainText('2018年9月')
  await expect(page.getByTestId('ats-item-section_headings-standard_titles')).toContainText('全部章节使用标准命名')
})

test('文本整改确认：逐条接受写入当前版本并生成一条修改历史', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(request, page, 'ATS 整改旅程', RAW_MESSY)
  await runDetection(page)

  const before = await historyCount(page)

  // 接受联系方式整改
  const contactItem = page.getByTestId('ats-remediation-rm-personal_info-entry-0')
  await expect(contactItem).toContainText('待处理')
  await contactItem.getByRole('button', { name: '接受' }).click()
  // 点击后的写入往返在宿主扫描窗可达25-35s（ticket-01 主仓实测），状态断言
  // 按套件既定45s预算等待（91c9018 同款），断言内容不变
  await expect(page.getByTestId('ats-status')).toContainText('生成一条修改历史', { timeout: NETWORK_ASSERT_TIMEOUT })
  await expect(contactItem).toContainText('已接受', { timeout: NETWORK_ASSERT_TIMEOUT })

  // 编辑时间格式整改并写入
  const educationItem = page.getByTestId('ats-remediation-rm-education-entry-0')
  await educationItem.getByRole('button', { name: '编辑' }).click()
  await educationItem
    .getByTestId('ats-remediation-rm-education-entry-0-edit-text')
    .fill('星河大学｜2018.09-2022.06（已核对）')
  await educationItem.getByRole('button', { name: '确认写入' }).click()
  await expect(page.getByTestId('ats-status')).toContainText('生成一条修改历史', { timeout: NETWORK_ASSERT_TIMEOUT })

  // 拒绝只翻状态，不改简历
  const skillsItem = page.getByTestId('ats-remediation-rm-skills-entry-0')
  const resumeBeforeReject = await currentResume(page)
  await skillsItem.getByRole('button', { name: '拒绝' }).click()
  await expect(page.getByTestId('ats-status')).toContainText('未修改简历', { timeout: NETWORK_ASSERT_TIMEOUT })
  const resumeAfterReject = await currentResume(page)
  expect(resumeAfterReject.resume!.structureRevision).toBe(resumeBeforeReject.resume!.structureRevision)

  const after = await historyCount(page)
  expect(after).toBe(before + 2) // 两次写入 = 两条修改历史（拒绝不产生历史）
  const resume = await currentResume(page)
  expect(sectionEntries(resume.resume!, 'personal_info')[0]).toBe('联系电话：13800000000')
  expect(sectionEntries(resume.resume!, 'education')[0]).toBe('星河大学｜2018.09-2022.06（已核对）')
  expect(sectionEntries(resume.resume!, 'skills')[0]).toContain('Python、**FastAPI**')
})

test('记录留存与单条删除：多条按时间倒序、确认删除不可恢复', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(request, page, 'ATS 记录旅程', RAW_MESSY)
  await runDetection(page)
  await runDetection(page)

  const items = page.getByTestId('ats-record-item')
  await expect(items).toHaveCount(2)
  // 时间倒序：最新一次检测在最前
  const firstStamp = await items.nth(0).locator('p').first().innerText()
  const secondStamp = await items.nth(1).locator('p').first().innerText()
  expect(firstStamp >= secondStamp).toBe(true)

  // 单条删除需确认：先弹确认框，取消不删，确认后不可恢复
  await items.nth(0).getByRole('button', { name: '删除' }).click()
  const deleteDialog = page.locator('[role="dialog"]').filter({ hasText: '永久删除 ATS 检测记录' })
  await expect(deleteDialog).toBeVisible()
  await expect(deleteDialog).toContainText('无法恢复')
  await deleteDialog.getByRole('button', { name: '取消' }).click()
  await expect(items).toHaveCount(2)

  await items.nth(0).getByRole('button', { name: '删除' }).click()
  await deleteDialog.getByRole('button', { name: '确认删除' }).click()
  await expect(page.getByTestId('ats-status')).toContainText('无法恢复')
  await expect(items).toHaveCount(1)
})

test('单条 ATS 记录可单独下载 PDF', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(request, page, 'ATS 导出旅程', RAW_MESSY)
  await runDetection(page)

  const downloadPromise = page.waitForEvent('download')
  await page.getByTestId('ats-record-item').first().getByRole('button', { name: '导出 PDF' }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe('offresume-ats-check.pdf')
  const path = await download.path()
  const bytes = await readFile(path)
  expect(bytes.subarray(0, 4).toString('latin1')).toBe('%PDF')
})

test('简历内容变化后旧记录保留但标记基于旧内容', async ({ page, request }) => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  await resetToVersion(request, page, 'ATS 旧内容旅程', RAW_MESSY)
  await runDetection(page)
  await expect(page.getByTestId('ats-record-stale')).toHaveCount(0)

  // 结构化编辑（内容变化）
  await page.evaluate(async () => {
    const resp = await fetch('/api/resume/current')
    const { resume } = (await resp.json()) as {
      resume: { rawRevision: number; structureRevision: number; sections: Array<{ type: string; entries: string[] }> }
    }
    const sections = resume.sections.map((section) =>
      section.type === 'skills' ? { ...section, entries: ['Python、FastAPI、MySQL'] } : section,
    )
    const put = await fetch('/api/resume/current/structured', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sections,
        raw_revision: resume.rawRevision,
        structure_revision: resume.structureRevision,
      }),
    })
    if (!put.ok) throw new Error(`structured HTTP ${put.status}`)
  })

  await page.reload()
  await expect(page.getByTestId('ats-record-stale')).toBeVisible()
  await expect(page.getByTestId('ats-record-stale')).toContainText('基于旧内容')
  // 结果详情同样标记，且评分快照仍可查看
  await expect(page.getByTestId('ats-result-stale')).toContainText('基于旧内容')
  await expect(page.getByTestId('ats-composite')).toContainText('33.3')
})
