# Linters

| 文件 | 用途 | 运行方式 |
|------|------|----------|
| [invariant-check.py](invariant-check.py) | 检查 harness 不变量相关的基础仓库事实（入口、关键目录、ADR 存在性、禁用模式启发式）；无规则命中时明确报告并 exit 0 | `python docs/harness/linters/invariant-check.py` |
| [spec-sync-check.py](spec-sync-check.py) | warning-only：active feature 的 spec/tasks/verify-report 对齐提示 | `python docs/harness/linters/spec-sync-check.py` |

- 实现均为 Python 3.10+ 标准库；`Path(__file__).resolve().parents[3]` 定位仓库根；subprocess 用参数数组。
- 项目自有门禁（ruff/eslint/vue-tsc/pytest/glossary）仍在各自命令与 CI，不被本目录替代。
- 运行期 Apply/Archive 证据记录在 `docs/specs/active/{feature}/verify-report.md`。
