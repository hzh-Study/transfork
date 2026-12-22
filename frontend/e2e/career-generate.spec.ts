import { expect, test } from '@playwright/test'
import { FILE_WALL_TIMEOUT, NETWORK_ASSERT_TIMEOUT } from './helpers'

// V2 工单 06：从职业档案生成简历用户旅程（真实后端，确定性拼装不调模型）。
// mock-api 不模拟职业档案端点，按约定显式 skip，不静默降低断言。

const MOCK_SKIP = 'mock-api 不模拟档案生成简历旅程，需要真实后端'

const UNCHECKED_MARKER = '未勾选的验证条目内容'
const DRAFT_MARKER = '草稿条目绝不出现'

test.describe('从档案生成简历', () => {
  test.skip(process.env.MOCK_API === '1', MOCK_SKIP)

  test.setTimeout(FILE_WALL_TIMEOUT)

  test('选择与预览、通用生成、定向生成、空选拒绝与取消不留数据', async ({ page, request }) => {
    // ---- 夹具：身份资料 + 条目（1 已核实选中源、1 已核实不勾选、1 草稿） ----
    const nameResp = await request.post('/api/identity-fields', {
      data: { kind: 'name', value: '张三' },
    })
    expect(nameResp.ok()).toBeTruthy()
    const phoneResp = await request.post('/api/identity-fields', {
      data: { kind: 'phone', value: '13800000000' },
    })
    expect(phoneResp.ok()).toBeTruthy()

    async function createEntry(payload: Record<string, unknown>, verify = false): Promise<number> {
      const resp = await request.post('/api/career-profile/entries', { data: payload })
      expect(resp.ok()).toBeTruthy()
      const entry = (await resp.json()).entry as { id: number }
      if (verify) {
        const statusResp = await request.post(`/api/career-profile/entries/${entry.id}/status`, {
          data: { status: 'verified' },
        })
        expect(statusResp.ok()).toBeTruthy()
      }
      return entry.id
    }

    const selectedWorkId = await createEntry(
      {
        entry_type: 'work_experience',
        title: '高级工程师',
        body: '负责服务端开发与架构设计',
        org: '星河科技',
        time_start: '2021-03',
        time_end: '2024-06',
      },
      true,
    )
    const uncheckedId = await createEntry(
      { entry_type: 'skill', title: UNCHECKED_MARKER, body: UNCHECKED_MARKER },
      true,
    )
    await createEntry({ entry_type: 'award', title: DRAFT_MARKER })

    const versionsBefore = async () => {
      const resp = await request.get('/api/resume-versions')
      expect(resp.ok()).toBeTruthy()
      return ((await resp.json()).versions as unknown[]).length
    }
    const baseline = await versionsBefore()

    // ---- 打开生成对话框 ----
    await page.goto('/')
    await page.getByRole('link', { name: '职业档案' }).click()
    await expect(page.getByRole('heading', { name: '职业档案' })).toBeVisible({
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await page.getByTestId('career-generate-button').click()
    const dialog = page.getByTestId('career-generate-dialog')
    await expect(dialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })

    // ---- 空选拒绝：不勾选直接生成 → 明确拒绝，不留新简历 ----
    await page.getByTestId('generate-name-input').fill('空选拒绝简历')
    await page.getByTestId('generate-submit-button').click()
    await expect(page.getByTestId('generate-error-message')).toContainText('未选择', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    expect(await versionsBefore()).toBe(baseline)

    // ---- 选择已核实条目（勾选顺序即条目顺序）+ 身份字段 ----
    await expect(page.getByTestId(`generate-entry-check-${selectedWorkId}`)).toBeVisible()
    await expect(page.getByTestId(`generate-entry-check-${uncheckedId}`)).toBeVisible()
    await page.getByTestId(`generate-entry-check-${selectedWorkId}`).check()
    // 未勾选的已核实条目：不进入预览与新简历
    await page.getByTestId('generate-identity-panel').getByRole('checkbox').first().check()

    // ---- 预览：展示选中内容、身份字段、模块映射；未选内容不出现 ----
    await page.getByTestId('generate-preview-button').click()
    const previewPanel = page.getByTestId('generate-preview-panel')
    await expect(previewPanel).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await expect(previewPanel).toContainText('高级工程师')
    await expect(previewPanel).toContainText('张三')
    await expect(previewPanel).toContainText('工作经历')
    await expect(previewPanel).toContainText('模块映射')
    await expect(previewPanel).not.toContainText(UNCHECKED_MARKER)
    await expect(previewPanel).not.toContainText('13800000000')

    // ---- 通用生成：新简历 + 只读档案生成来源快照 ----
    await page.getByTestId('generate-name-input').fill('通用生成简历')
    await page.getByTestId('generate-submit-button').click()
    await expect(page.getByTestId('career-status-message')).toContainText('已生成简历版本「通用生成简历」', {
      timeout: NETWORK_ASSERT_TIMEOUT,
    })
    await expect(dialog).toBeHidden()

    const afterGeneric = await request.get('/api/resume-versions')
    expect(afterGeneric.ok()).toBeTruthy()
    const genericVersions = (await afterGeneric.json()).versions as {
      id: number
      name: string
      profile_source: { kind: string; source: { entry_ids: number[] } } | null
    }[]
    expect(genericVersions.length).toBe(baseline + 1)
    const generic = genericVersions.find((v) => v.name === '通用生成简历')
    expect(generic).toBeTruthy()
    expect(generic!.profile_source).toBeTruthy()
    expect(generic!.profile_source!.kind).toBe('profile_generation')
    // 未选/未勾选条目绝不进入来源快照
    expect(generic!.profile_source!.source.entry_ids).toContain(selectedWorkId)
    expect(generic!.profile_source!.source.entry_ids).not.toContain(uncheckedId)

    // 新简历正文：含选中内容与身份字段，不含未选内容
    const currentResp = await request.get('/api/resume/current')
    expect(currentResp.ok()).toBeTruthy()
    const current = (await currentResp.json()).resume as {
      rawText: string
      parseStatus: string
      sections: { type: string; entries: string[] }[]
    }
    expect(current.parseStatus).toBe('parsed')
    expect(current.rawText).toContain('高级工程师')
    expect(current.rawText).toContain('张三')
    expect(current.rawText).not.toContain(UNCHECKED_MARKER)
    expect(current.rawText).not.toContain(DRAFT_MARKER)
    expect(current.rawText).not.toContain('13800000000')
    expect(current.sections.every((s) => s.entries.length > 0)).toBe(true)

    // ---- 定向生成：填写后取消（关闭）不留新简历与岗位目标 ----
    await page.getByTestId('career-generate-button').click()
    await expect(dialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await page.getByTestId(`generate-entry-check-${selectedWorkId}`).check()
    await page.getByTestId('generate-mode-targeted').check()
    await expect(page.getByTestId('generate-targeted-fields')).toBeVisible()
    await page.getByTestId('generate-position-input').fill('后端工程师')
    await page.getByTestId('generate-jd-input').fill('负责服务端开发\n要求熟悉 Python')
    await page.getByTestId('generate-company-input').fill('星河科技')
    await page.getByTestId('generate-name-input').fill('定向取消简历')
    await page.getByTestId('generate-close').click()
    await expect(dialog).toBeHidden({ timeout: NETWORK_ASSERT_TIMEOUT })
    expect(await versionsBefore()).toBe(baseline + 1)

    // ---- 定向生成：成功创建新简历 + 岗位目标 ----
    await page.getByTestId('career-generate-button').click()
    await expect(dialog).toBeVisible({ timeout: NETWORK_ASSERT_TIMEOUT })
    await page.getByTestId(`generate-entry-check-${selectedWorkId}`).check()
    await page.getByTestId('generate-mode-targeted').check()
    await page.getByTestId('generate-position-input').fill('后端工程师')
    await page.getByTestId('generate-jd-input').fill('负责服务端开发\n要求熟悉 Python')
    await page.getByTestId('generate-company-input').fill('星河科技')
    await page.getByTestId('generate-name-input').fill('定向生成简历')
    await page.getByTestId('generate-submit-button').click()
    await expect(page.getByTestId('career-status-message')).toContainText(
      '已生成简历版本「定向生成简历」，岗位目标「后端工程师」已创建',
      { timeout: NETWORK_ASSERT_TIMEOUT },
    )

    const afterTargeted = await request.get('/api/resume-versions')
    const targetedVersions = (await afterTargeted.json()).versions as { id: number; name: string }[]
    expect(targetedVersions.length).toBe(baseline + 2)
    const targeted = targetedVersions.find((v) => v.name === '定向生成简历')
    expect(targeted).toBeTruthy()
    const targetsResp = await request.get(`/api/resume-versions/${targeted!.id}/job-targets`)
    expect(targetsResp.ok()).toBeTruthy()
    const targets = (await targetsResp.json()).targets as { position_name: string; company: string | null }[]
    expect(targets.length).toBe(1)
    expect(targets[0].position_name).toBe('后端工程师')
    expect(targets[0].company).toBe('星河科技')
  })
})
