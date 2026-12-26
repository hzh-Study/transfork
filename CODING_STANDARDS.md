# Coding standards

评审阶段读本文件；实现者经 CLAUDE.md 的指针按需到达。机械可检的规则（格式、未定义名、类型）活在 ruff / eslint / vue-tsc / CI 里，不在此重复。

## 导航指针

- **术语** → `GLOSSARY.md`：命名与用户可见文案使用表内术语；表中 `_Avoid_` 条目（如指代当前简历内容时的「原文」）是评审打回项。无条件词条由 `scripts/check-glossary-avoid.py` 在 pre-push/CI 机械强制（作用域：`.py` 字符串字面量与 `.vue` 模板）；带条件词条与「是否用户可见」的边界留给本文件的评审判断。
- **架构** → `docs/adr/0001`（单可信使用者实例）、`docs/adr/0002`（版本化解析状态）：违反 ADR 的实现直接打回。
- **产品边界** → `docs/product/requirements.md` 与 `.scratch/<feature>/spec.md` 的 Out of Scope：范围外功能先开票再实现。
- **流程** → `docs/agents/issue-tracker.md`、`docs/agents/triage-labels.md`、`docs/agents/domain.md`。

## 判断规则（评审时执行）

1. **依赖钉住**：直接依赖 `==` 精确版本；造成过破坏性升级的传递依赖显式列入 `backend/requirements.txt`（pymysql 案例）；改动依赖后用 `python scripts/regen_lock.py` 重生成 lock（强制走仓库 venv，勿手搓 freeze）。lock 同步由 `scripts/check-lock-sync.py` 在 pre-push 与 CI 强制执行，评审无需人工 diff 两文件。
2. **测试断言不放宽**：修测试只允许修竞态、导航路径、文案/枚举对齐；若改动让原本失败的断言变得能过，提交说明必须写明原断言为何本就不成立（对照规格）。
3. **后端单文件**：路由与模型放 `backend/app/main.py`（CLAUDE.md 约定）；拆分模块前先改 CLAUDE.md 与本条。
4. **重复三处即抽**：同一校验链、快照构造或文案渲染出现第三处拷贝时，抽共享函数/组件（retry 端点、简历过期四条件、`retrySnapshotText` 皆此规则产物）。已知唯一事实源：测试清库表清单只从 `backend/tests/conftest.py` 的 `TABLES` 导入，新测试文件不再自声明。
5. **改动走分支 + PR，checks 全绿才合**：一切改动（含小修）推到 feature 分支、开 PR，用 `gh pr merge <n> --squash --auto` 等 CI 绿后自动合入；pre-push 钩子仍是推送前的第一道本地检查。main 的分支保护状态不在此复述（真源：`gh api repos/<owner>/<repo>/branches/main/protection`），需要时现场查。
6. **e2e 断言预算族**：点击/提交等跟随网络的动作之后的状态断言引用 `frontend/e2e/helpers.ts` 的 `NETWORK_ASSERT_TIMEOUT`，单文件 `describe` 墙引用 `FILE_WALL_TIMEOUT`（≥ 各断言预算之和）。新 spec 里出现网络动作后默认 5s 断言、或自造墙值/预算字面量 = 评审打回；字面量本身由 eslint 机械拦截（`timeout:` 后接字面量报错），机理与实测数据见 `docs/e2e.md`。
7. **合并冲突解决**：结构化文本（代码/YAML）冲突取一边整文件（`git checkout --ours|--theirs -- <file>`）再把另一边 delta 逐段重放，禁止正则或逐块「聪明合并」（曾在 ci.yml 上拼碎缩进）；改完跑该文件族门禁（py→ruff+compileall，ts/vue→eslint+vue-tsc，yml→actionlint）再提交。并行分支由后合入方在自己分支上先合并集成 tip、解完冲突回推。
8. **折叠/隐藏改动先查 e2e 可见性**：给视图加折叠、`v-if`/`v-show` 隐藏、把可见元素移进展开区之前，先 grep `frontend/e2e` 对该页 testid/文案的可见性断言；新增折叠状态默认必须展开，收起只能源于用户显式点击（e2e 不会替它点开）。改 `frontend/src/styles/` 的组件覆盖层时，对受影响的按钮/状态用 Playwright `evaluate` 断言 computed style 而非只读规则文本——级联覆盖（同优先级后加载压掉前规则）只在渲染层可见，lint/build/行为断言都抓不到（曾致主 CTA 整体渲染为白底）。
