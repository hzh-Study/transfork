# 06: 导出简历文档

**What to build:** 用户可从当前结构化简历或完整优化记录生成可读的纯文本、Markdown、PDF 和 `.docx` 文件，并可继续将单条优化记录导出为纯文本或 Markdown。每次导出明确显示内容来源与简历版本。

**Blocked by:** 01: 管理简历版本并迁移 MVP 数据

**Status:** ready-for-agent

- [x] 当前结构化简历和完整全文优化记录可导出纯文本、Markdown、PDF 与 `.docx`；原有纯文本/Markdown 能力保持可用。
- [x] 单条优化记录仍可导出纯文本和 Markdown；不生成会被误认为完整简历的单条 PDF/Word 文件。
- [x] 全文文件使用单栏标准模板，保持模块、条目及未识别内容顺序，避免复杂图片和表格。
- [x] 导出前和下载结果中均显示所选来源与简历版本名称；诊断记录与原始简历文本不提供单独复制/导出。
- [x] 过期结构化内容不可作为导出来源；存在未保存草稿时可按 MVP 行为导出，但必须明确标记未保存状态。（过期 409 已由 pytest 覆盖；未保存草稿导出的浏览器旅程 pending e2e）
- [x] 使用固定结构化简历夹具验证 PDF/`.docx` 文件可读取且顺序/内容正确；Playwright 验证下载旅程与来源标识。（夹具契约测试已过 pytest；Playwright 下载旅程 pending e2e：`frontend/e2e/export-resume-documents.spec.ts`）

## Comments

- 2026-12-21 验收：pytest 5 contract+7 api 绿（全量 264）；e2e frontend/e2e/export-resume-documents.spec.ts 10 旅程在终验四轮全绿中实跑通过（isolated 84/0×2、mock 31/0×2 @ f38866a，评审整改后复跑仍全绿 @ f2babaa）；门禁 ruff/build/lock-sync 全过。集成分支 integration/offresume-v1，验收完成，待人工复核。
