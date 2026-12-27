# Hooks 总览

> 区分三类机制，避免与宿主原生 hooks 混淆。

## 1. Runtime hooks（宿主 settings 写入）

- 由 Host Kit `project_hooks` 契约定义，经 `scripts/project_hooks_cli.py` 合并进 `.claude/settings.json`（Claude Code）。
- 作用：编辑后快速项目检查（linter 调用），失败以警告/门禁形式反馈，不替代 Apply 的 verify-report。
- 目标 linter：`docs/harness/linters/invariant-check.py`、`docs/harness/linters/spec-sync-check.py`。
- 配置真源：插件 `resources.project_hooks` + 本仓 settings；本目录不重复粘贴 payload。

## 2. Workflow gates（工作流门禁）

- 由 `/helix:propose` → `/helix:apply` → `/helix:archive` 在需求阶段执行。
- 证据落盘：`docs/specs/active/{feature}/verify-report.md`（测试 + Standards/Spec 双轴评审）。
- Archive 前校验完成证据与知识修改建议确认。

## 3. Review checklists（评审清单）

| 文件 | 用途 |
|------|------|
| [post-action.md](post-action.md) | 写后快速自检：不变量与 specs/evidence 一致性 |
| [cr-checklist.md](cr-checklist.md) | CR/PR 检查清单：规范、invariants、架构、tasks、验证、finding 对账 |

## 与 CI 的关系

- 仓库既有门禁（ruff、eslint、vue-tsc、pytest、glossary、lock-sync、e2e）保持不动。
- HelixHarness hooks 只增加「约束文档与需求工件」维度的检查，不降低既有 CI。
