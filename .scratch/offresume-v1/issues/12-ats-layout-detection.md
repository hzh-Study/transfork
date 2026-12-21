# 12: 检测简历文件的 ATS 版式

**What to build:** 扩展 ATS 检测，让用户可使用简历版本中已保留的源文件，或本次临时选择的 PDF/`.docx` 检查图片、表格、字体与布局等 ATS 版式风险。纯版式问题只给定位和修正说明，不写回结构化内容。

**Blocked by:** 05: 导入 PDF 和 DOCX 简历; 11: 检测简历文本的 ATS 适配度

**Status:** ready-for-agent

- [x] ATS 检测默认使用该简历版本已保留的导入源文件；没有保留文件时用户可为本次检测临时选择 PDF 或 `.docx`，仅本次读取、不持久化。（后端默认保留源文件、显式三选一与临时文件不持久化已 pytest 验证；来源选择 UI 旅程 pending e2e）
- [x] 用户选择临时文件时显示文件名及“仅本次读取、不保存”说明；若可能与版本内容不一致，提示核对但不阻断。（文件名/隐私说明/不一致提示的后端字段与非阻断行为已 pytest 验证；UI 显示 pending e2e）
- [x] 本地解析文件版式，检测图片、表格、特殊符号、字体/布局或创意排版等风险；无可检测版式来源时明确列出版式无法检测项。
- [x] ATS 检测记录显示来源类型和来源名称。所用源文件被修改、替换或删除时，既有记录保留并标记基于旧内容。（source_kind/source_name 字段与源文件删除后的 source_stale 读取标记已 pytest 验证；列表/详情展示 pending e2e）
- [x] 纯版式整改只提供问题位置和修正说明，不提供结构化简历写回动作；文本整改继续复用工单 11 的本地规则与建议确认流程。
- [x] 版式检测完全本地，不调用模型、不外发简历。复用工单 11 的记录列表、单条删除确认、覆盖标记及 PDF 单独导出行为。
- [x] 固定 PDF/`.docx` 夹具的模块契约测试验证可检测和无法检测分类；Playwright 验证文件来源选择、隐私提示、记录标记与 ATS PDF 下载路径。（模块契约测试 11 条已 pytest 验证；e2e 规格 frontend/e2e/ats-layout.spec.ts 已写，pending e2e）

## Comments

- 2026-12-21 验收：pytest 11 contract+13 api 绿（全量 264）；e2e frontend/e2e/ats-layout.spec.ts 5 旅程在终验四轮全绿中实跑通过（isolated 84/0×2、mock 31/0×2 @ f38866a，评审整改后复跑仍全绿 @ f2babaa）；门禁 ruff/build/lock-sync 全过。集成分支 integration/offresume-v1，验收完成，待人工复核。
