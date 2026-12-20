# Coding standards

评审阶段读本文件；实现者经 CLAUDE.md 的指针按需到达。机械可检的规则（格式、未定义名、类型）活在 ruff / eslint / vue-tsc / CI 里，不在此重复。

## 导航指针

- **术语** → `GLOSSARY.md`：命名与用户可见文案使用表内术语；表中 `_Avoid_` 条目（如指代当前简历内容时的「原文」）是评审打回项。
- **架构** → `docs/adr/0001`（单可信使用者实例）、`docs/adr/0002`（版本化解析状态）：违反 ADR 的实现直接打回。
- **产品边界** → `docs/product/requirements.md` 与 `.scratch/<feature>/spec.md` 的 Out of Scope：范围外功能先开票再实现。
- **流程** → `docs/agents/issue-tracker.md`、`docs/agents/triage-labels.md`、`docs/agents/domain.md`。

## 判断规则（评审时执行）

1. **依赖钉住**：直接依赖 `==` 精确版本；造成过破坏性升级的传递依赖显式列入 `backend/requirements.txt`（pymysql 案例）；改动依赖后用 `python scripts/regen_lock.py` 重生成 lock（强制走仓库 venv，勿手搓 freeze）。lock 同步由 `scripts/check-lock-sync.py` 在 pre-push 与 CI 强制执行，评审无需人工 diff 两文件。
2. **测试断言不放宽**：修测试只允许修竞态、导航路径、文案/枚举对齐；若改动让原本失败的断言变得能过，提交说明必须写明原断言为何本就不成立（对照规格）。
3. **后端单文件**：路由与模型放 `backend/app/main.py`（CLAUDE.md 约定）；拆分模块前先改 CLAUDE.md 与本条。
4. **重复三处即抽**：同一校验链、快照构造或文案渲染出现第三处拷贝时，抽共享函数/组件（retry 端点、简历过期四条件、`retrySnapshotText` 皆此规则产物）。
5. **改动走分支 + PR，checks 全绿才合**：main 已启用分支保护（4项 required checks + enforce_admins），**直接 push 会被 GH006 拒绝**——一切改动（含小修）推到 feature 分支、开 PR，用 `gh pr merge <n> --squash --auto` 等 CI 绿后自动合入；pre-push 钩子仍是推送前的第一道本地检查。
