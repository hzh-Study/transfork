# OffResume MVP 浏览器级 E2E 验收报告（playwright-e2e）

- 日期：2026-12-20
- 仓库/分支：`C:/Users/20992/Desktop/xm/code/transfork` @ `integration/offresume-mvp`（含缺口 A/B 合并后）
- 后端：自建 uvicorn（`.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8002`），`DATABASE_URL=mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume_e2e`，`OFFRESUME_ENCRYPTION_KEY` 取自 `offresume-env/enc.key`
- 前端：Playwright webServer 自起 vite（5173），`API_PROXY_TARGET=http://127.0.0.1:8002` 在启动 playwright 的同一环境导出
- 真后端命令：`API_PROXY_TARGET=http://127.0.0.1:8002 npx playwright test --workers=1 --reporter=list`（共享单库必须串行，避免跨 spec 状态互踩）
- mock 回归命令：`npm run test:e2e:mock`（默认 7 workers，脚本自起 mock-api:18080 + API_PROXY_TARGET=18080）

## 一、真后端全套结果：17/17 通过

最终一轮（修复后）用例级结果：

| Spec | 用例 | 结果 |
|---|---|---|
| delete-and-clear.spec.ts | 用户可删除单条优化记录，删除后对应任务标记结果已删除 | ✅ 通过（5.9s，**未 skip**） |
| delete-and-clear.spec.ts | 用户可删除当前简历，关联记录和任务一并清除 | ✅ 通过（0.8s，**未 skip**） |
| delete-and-clear.spec.ts | 用户可清空全部本地数据，确认后简历、记录、任务和配置全部消失 | ✅ 通过（0.7s，**未 skip**） |
| diagnosis.spec.ts | 用户可以预览并完成全文诊断，保存三维证据和独立诊断记录 | ✅ 通过（3.2s） |
| diagnosis.spec.ts | 任一维度信息不足时不计算综合分 | ✅ 通过（3.2s） |
| full-resume-polish.spec.ts | 全文润色预览并发送当前简历，默认过滤身份信息且原样保留实际发送的未识别内容 | ✅ 通过（3.2s） |
| model-config.spec.ts | 用户可以管理多套模型配置，连接测试只发送密钥和最小请求且错误脱敏 | ✅ 通过（5.8s） |
| results.spec.ts | 结果页通过真实统一记录接口显示优化和诊断记录 | ✅ 通过（有真实记录时类型断言成立） |
| resume-intake.spec.ts | 8 个用例（录入/导入/空内容/解析失败/结构编辑/保存失败草稿/重解析/导入确认） | ✅ 8/8 通过 |
| task-retry.spec.ts | 模型服务失败后任务进入 failed，用户可预览输入与配置并重试成功 | ✅ 通过（4.6s，真后端下不触发 MOCK_API skip） |

合计 **17 passed / 0 failed / 0 skipped**（exit 0）。

## 二、delete-and-clear 的 test.skip 守卫行为（重点核对）

- **真实后端 + 有数据时：3 个用例全部真正执行，守卫不触发。** 数据准备按 spec 自身的方式（应用 API 全流程）：脚本走 `PUT /api/resume/current`（保存+本地解析）→ `POST /api/model-configs` + `select` + `confirm-resume-outbound` → `POST /api/optimization-tasks` + `/start`（对本地受控 OpenAI 兼容服务）→ 任务 succeeded 生成 1 条 `entry_optimization` 记录。日志确认 3 个用例均带耗时执行、无 skip 标记。
- **无数据/mock 时守卫正确跳过：** mock 回归中用例 1（无记录）、用例 2（无简历）显示 `-`（skipped，理由文案分别为 "no records to delete…" / "no current resume…"），用例 3（仅需 API 可达）正常执行并通过。
- **首轮真后端跑出的 5 个失败均为测试代码问题，非产品缺陷**，证据：
  - 用例 1/3：uvicorn 日志显示 `DELETE /api/optimization-records/… 200`、`DELETE /api/clear-all 200` **先于**测试的 afterDelete/afterClear GET 完成——测试在点击确认后立刻 fetch，与 UI 异步 DELETE 竞态（前端在 fetch 返回后才渲染成功提示）。直连 `curl -X DELETE 8002/api/clear-all` 后配置立即清空，证明后端删除逻辑正确。
  - diagnosis/model-config 的失败为定位器歧义/字面文案不匹配/未走完导航路径（见修复清单），修复后旅程全程走通（含 SSE 流式、受控模型请求体断言、401 脱敏断言）。

## 三、mock 回归（`npm run test:e2e:mock`）

修复前基线与修复后干净重跑（先清掉占用 18080 的残留 mock-api 进程再跑）**完全一致，无回归**：

- **10 passed / 3 skipped / 4 failed**（两次同 spec 集合）
- 通过：results(1) + resume-intake(8) + delete-and-clear 用例 3(1)
- 跳过：task-retry（MOCK_API=1 守卫）、delete-and-clear 用例 1/2（mock 无数据）
- 失败 4 个均为**修复前即存在的结构性失败**（与 exploration §3 预测的"仅 resume-intake + delete-clear#3 + results 可在 mock 跑"完全吻合）：
  1. diagnosis 用例 1：mock-api 的 resume PUT 返回空 sections，预览内容断言无法成立；且需真实后端代理调用 spec 内嵌受控模型（`diagnosisService.requests` 断言）
  2. diagnosis 用例 2：同上 + 7 workers 共享同一内存 mock 的跨用例状态干扰
  3. full-resume-polish：mock-api 缺 `POST /api/resume-polish-preview`、`/api/resume-polish-tasks` 端点（exploration §3.1 已列明）
  4. model-config：mock 的 `test-connection` 直接回 `success` 不转发请求，`modelService.requests` 断言（line 84）必然为 0——需真实后端发起真实连接测试
- 结论：mock 回归与基线持平（10/3/4），4 个失败属 mock 基础设施保真度限制而非本次修改引入；这 4 条旅程已由真后端全套 17/17 完整覆盖。可选后续改进：为 diagnosis/polish/model-config 增加与 task-retry 相同的 `MOCK_API` 跳过守卫（属测试代码，本次为保持变更最小未做）。

## 四、测试代码修复清单（仅 `frontend/e2e/*.spec.ts`，共 3 文件 12 处）

全部为测试侧问题；产品代码零改动。分类依据：产品行为符合规格且直连 API 验证正确 / 文案与 UI 自 ticket 提交起一致 / spec 未驱动完整 UI 路径。

### delete-and-clear.spec.ts（2 处）
1. 用例 1：点击"确认删除"后先等 `已永久删除记录` 状态提示出现（该提示在 DELETE 响应返回后渲染）再 fetch 校验——消除与异步 DELETE 的竞态；断言语义不变（记录必须从 `/api/results` 消失）。
2. 用例 3：点击"确认清空"后先等 `全部本地数据已清空` 提示再校验——同上；resume/configs/records 三断言不变。

### diagnosis.spec.ts（5 处）
3. 用例 1（line ~144）：首页"全文诊断"按钮只做 `router.push('/diagnosis')`，预览对话框由诊断页自己的"全文诊断"按钮打开（`begin()`）——补"等 h1 出现 + 点诊断页按钮"两步，走完真实 UI 路径；后续预览内容/身份过滤/请求体断言全部保留。
4. 用例 2（line ~175）：开头按 task-retry/full-resume-polish 既定模式（commit 0511aff）先 `DELETE /api/resume/current` 清理前序遗留简历——否则按钮为"预览并重新解析"，`/保存并解析/` 永远匹配不上。
5. 用例 2：同 3 的对话框打开路径修复。
6. 用例 1：`getByText('诊断记录已保存')` 同时命中状态提示与对话框内说明文案（strict violation）——改 `{ exact: true }` 只匹配状态提示。
7. 用例 1：`getByText('不是招聘结果预测')` 同时命中页头与记录免责声明——限定在 `aria-label="诊断结果"` 区域内断言免责声明可见。
8. 用例 2：`getByText(/综合分[:：]/)` 期望 0 与 UI 自 ticket 06 提交起就有的"综合分：信息不足，不计算"状态文案冲突（该文案明确"不计算"，符合规格"任一维度信息不足时不计算综合分"）——改为 `/综合分[:：]\s*\d/` 计数为 0，即"不显示任何计算出的数值"；配合保留的"信息不足"与"任一维度信息不足时不计算综合分"断言，语义不放宽。

### model-config.spec.ts（5 处）
9. line 72：保存成功后新建对话框关闭（`dialog.value = null` 自始如此），API Key 输入框随表单移除——`toHaveValue('')` 不可能成立，改 `toHaveCount(0)`（表单不残留）；"编辑对话框不回填明文 key"的原意由既有 line ~104 `toHaveValue('')`（编辑态）继续覆盖。
10. line 78-80：连接测试说明三处字面文案按 ticket 03 原话写死，但 UI 自 29c20c8 起文案为"会向目标**模型**服务发送…""不会发送**任何**简历""此测试**不会授予简历外发授权**"——语义等价覆盖 ticket 03 三项披露（发送 Key+最小请求 / 不发简历 / 不替代外发确认），断言改为对齐实际文案。
11. line 120：页面同时渲染主错误与技术详情两个 `role="alert"`，`getByRole('alert')` strict violation——取 `.first()`（两者均含"认证失败"）。
12. line 129：配置卡上还有"删除 API Key"按钮，`name: '删除'` 非精确匹配命中两个——改 `{ exact: true }`。

### 未修改
- `results.spec.ts`：仓库中（commit 0511aff）已按 exploration §3 修正为 `['entry_optimization','full_resume_polish','resume_diagnosis']`，真后端有记录时通过，无需再改。
- `scripts/mock-api.mjs`、`backend/**`：不在允许修复范围内（mock 保真度问题与 4 个 mock 结构性失败只记录不修改）。

## 五、过程记录（逐轮推进）

| 轮次 | 命令 | 结果 |
|---|---|---|
| 真后端 #1（修复前） | `npx playwright test --workers=1` | 12 passed / 5 failed（delete-clear×2 竞态、diagnosis×2 路径/遗留态、model-config line 72） |
| mock 基线（修复前） | `npm run test:e2e:mock` | 10 passed / 3 skipped / 4 failed |
| 真后端 #2 | 修竞态+导航路径后 | 14 passed / 3 failed（诊断 strict/综合分正则/连接测试文案） |
| 真后端 #3 | 修 strict+正则+文案后 | 16 passed / 1 failed（alert 歧义） |
| 真后端 #4 | 修 alert 后 | 16 passed / 1 failed（"删除"按钮歧义） |
| 真后端 #5（最终） | 修 exact 后 | **17 passed / 0 failed** |
| mock（修复后，干净重跑） | `npm run test:e2e:mock` | 10 passed / 3 skipped / 4 failed（与基线一致，无回归） |

## 六、结论

- 真后端浏览器级 E2E 全套 **17/17 通过**，覆盖 resume-intake、model-config、full-resume-polish、diagnosis、results、delete-and-clear、task-retry 全部 7 个 spec。
- delete-and-clear 的 skip 守卫在"真实后端 + 有数据"时**确实不跳过、真正执行**；无数据时按设计跳过。
- mock 回归与修复前基线持平，4 个失败为既有的"需真实后端"结构性限制（exploration §3 已预测），非回归。
- 全部修改限于 `frontend/e2e/*.spec.ts` 测试代码（3 文件 12 处），产品代码零改动；未发现需要记为产品缺陷的失败项。
