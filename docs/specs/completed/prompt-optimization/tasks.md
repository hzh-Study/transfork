---
feature: prompt-optimization
status: completed
---

# prompt-optimization · Tasks

> 这里只记录可独立完成并验证的端到端任务、可选 AC 引用、依赖和进度；不得复制 Spec 的背景、方案、决策或测试设计。

| ID | Task | Covers | Blocked By | Status |
|---|---|---|---|---|
| T-01 | 用统一六段式框架重写全部 6 个系统提示函数并内嵌输出前自检清单，更新受影响断言并新增框架/自检/无示例契约测试 | AC-01, AC-02, AC-05 | — | completed |
| T-02 | 为 JSON 输出路径实现校验失败携带错误反馈自动重试一次（仅格式类错误），重试成功/最终失败的任务级测试 | AC-03, AC-05 | T-01 | completed |
| T-03 | 为整份润色/单条优化纯文本输出实现未识别片段逐字包含校验并接入同一重试机制，补齐片段缺失/完整用例 | AC-04, AC-05 | T-02 | completed |
