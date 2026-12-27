---
feature: repo-slim
status: completed
---

# repo-slim · Tasks

| ID | Task | Covers | Blocked By | Status |
|---|---|---|---|---|
| T-01 | 将历史需求 spec/工单与验收笔记原样归档到独立 archive 目录，删除整个旧工单目录（含 UI 改版截图、截图脚本与一次性改版计划），并把 CI/e2e 报告输出改道到已忽略的测试产物目录、清理相关忽略规则 | AC-01, AC-02, AC-03, AC-05 | — | completed |
| T-02 | 删除旧 agent 文档目录与原型页，改写入口文档（CLAUDE.md、CODING_STANDARDS.md）中所有指向旧体系的引用并并入领域阅读约定，同时清理本地非内容垃圾 | AC-01, AC-03, AC-04 | — | completed |
| T-03 | 完整通读术语表，与 ADR 及代码核对一致性并就地修正发现的不一致 | AC-06 | — | completed |
| T-04 | 执行既有门禁组合与全仓残留引用检索，验证全部 AC 通过 | AC-07, AC-01 | T-01, T-02, T-03 | completed |
