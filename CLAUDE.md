# transfork

## Project structure

- `docs/archive/` — 历史需求沉淀（offresume-mvp/v1/v2 需求 spec 与工单、验收笔记），只读归档，不再更新
- `docs/product/requirements.md` — baseline product requirements
- `GLOSSARY.md` — domain terms (read before naming anything)
- `docs/adr/` — architectural decision records
- `backend/app/main.py` — FastAPI application (all routes and models in one file)
- `frontend/src/` — Vue 3 app (views, stores, domain modules)
- `frontend/e2e/` — Playwright tests (browser-level only)
- 样式 → `frontend/src/styles/`（响应式断点集中在 `overlays.css` 响应式区；加载顺序见 `main.ts` 注释）
- `docker-compose.yml` — MySQL 8.0 for local development

## Domain docs

Single-context repo: read `GLOSSARY.md` and `docs/adr/` before exploring areas that touch naming or architectural decisions. If either is missing, proceed silently — don't flag its absence or suggest creating it upfront. 需求与工单工件统一走 HelixHarness（`docs/specs/`），历史工件只读存于 `docs/archive/`。

## Standards

- `CODING_STANDARDS.md` — review-time judgement rules and navigation pointers; read when reviewing a diff, not while implementing.
- **合并后只留 main**：我方 PR 合并落地后立即删除该分支（本地 `git branch -D <name>`、远端 `git push origin --delete <name>`），残留的已合并/已关闭远端分支一并清理；完成标准是 `git fetch --prune` 后 `git branch -a` 与 `git ls-remote --heads origin` 都只剩 `main`（本地 tracking 引用会过期说谎，以 ls-remote 为准）。挂着未合并 PR 的分支（如活跃 dependabot）不动；分支历史由已合并 PR 承载，不拿分支当存档。

## Commands

- `npm run build` — typecheck + Vite production build
- `npm run lint` — ESLint on `frontend/src` + `frontend/e2e`（纯检查；修文件用 `npm run lint:fix`）
- `npm run test:e2e:isolated` — 真后端 Playwright（隔离库+端口清理；本地日常用这条）
- `npm run test:e2e:mock` — Playwright + Mock API（无 Python/Docker）
- 裸 `npm run test:e2e` 会清空本地开发库——本地只用上面两条
- `pytest -q` — backend API/acceptance tests (needs MySQL; prints slowest 25; see `backend/tests/`)
- `npm run test:backend:quick` — small deterministic backend smoke/contract loop
- `npm run test:backend:core` — medium API/domain regression loop
- `pytest -q -m slow` / `pytest -q -m restart` — run deliberate timeout or process-restart coverage separately
- `ruff check backend/` + `ruff format --check backend/` — Python lint/format（与 CI/pre-push 同门禁）
- `python scripts/check-glossary-avoid.py` — GLOSSARY Avoid 词条检查（pre-push/CI 强制）
- E2E 运维（互斥锁、断言预算族、端口/库约定）→ `docs/e2e.md`

## HelixHarness 导航

### 目录导航

- `docs/harness/index.md`：项目约束入口。
- `docs/knowledge/index.md`：当前知识入口，按“文件/目录、定位、加载时机”选择相关叶子。
- `docs/specs/active/<feature>/`：当前需求；Propose 生成 `spec.md`、`tasks.md`，Apply 生成 `verify-report.md`。
- `docs/specs/completed/<feature>/`：通过 Archive 门禁后归档的三份工件。
- `docs/hooks/`：runtime hooks 说明、写后检查与 CR 清单。
- 前端源码：`frontend/src/{views,components,stores,domain,styles}`；路由 `router.ts`；构建配置在仓库根（`vite.config.ts`、`tsconfig.json`、`eslint.config.mjs`）。
- 前端知识叶：`docs/knowledge/{structure,build,style,routes,state,api-endpoints,components}.md`。
- 前端约束叶：`docs/harness/invariants/{component,state,api}.md`、`architecture/layering.md`、`infrastructure/{build,types,lint}.md`。

### 关键约束速览

1. **单可信使用者实例，无账号/RBAC**（ADR-0001）——禁止未改 ADR 就加多用户隔离。
2. **业务正文信封加密 + API Key 分层封装**（ADR-0003）——新敏感列必须走既有加密，密钥不进日志/源码。
3. **简历版本化解析与过期结构只读**（ADR-0002）——过期结构不得编辑/AI/导出，须重新解析。
4. **隐私外发门禁**——默认不外发；身份信息默认剔除须按次放行。
5. **术语 Avoid + 依赖钉版 + 后端单入口 main.py**（GLOSSARY / CODING_STANDARDS）。
6. **前端 API 只经 `domain/*-api.ts`**；跨 Store 依赖遵守 `invariants/state.md` 白名单。
7. **组件 PascalCase + 共享 Dialog 引用方评估**；样式令牌/断点位置见 `knowledge/style.md`。
8. **`npm run build` 含 vue-tsc；e2e 禁止裸 `test:e2e` 清库**（用 isolated/mock）。

完整条目见 `docs/harness/index.md`（含前端叶索引）与各 `invariants/`、`infrastructure/` 叶。

### Agent 工作规则

读取当前宿主原生入口与项目索引，按任务范围加载约束和知识。完整命令以插件 `commands/` 为准。
按需加载：实现/评审前读 `docs/harness/index.md` 相关叶子 + `docs/knowledge/index.md` 相关叶子，不整库读入。
前端改动优先加载：invariants/component|state|api + knowledge/components|state|api-endpoints|style。
保留用户已有内容；实现、验证和归档必须有实际工件证据。Apply 内部执行 Standards 与 Spec 双轴评审。
归档前展示知识修改建议并按用户确认的精确范围更新；提交和推送遵循当前命令的授权规则。

<!-- helix:commands:start -->
## 常用命令

按当前宿主选择入口；同一项目可由多个宿主使用，保留两组指引。

| 命令 | Cursor / Antigravity | Claude Code / Codex / Pi Coding Agent |
| --- | --- | --- |
| 初始化 | `/helix-init` | `/helix:init` |
| 需求规划 | `/helix-propose` | `/helix:propose` |
| 执行实现 | `/helix-apply` | `/helix:apply` |
| 归档 | `/helix-archive` | `/helix:archive` |
| 单元测试 | `/helix-ut` | `/helix:ut` |
| 修复未归档需求 | `/helix-bug-fix` | `/helix:bug-fix` |
| 更新插件 | `/helix-update` | `/helix:update` |
| 查看状态 | `/helix-status` | `/helix:status` |
| 用户配置 | `/helix-config` | `/helix:config` |

Cursor / Antigravity 使用 `/helix-propose <feature> <requirement-or-path> --loop`；Claude Code / Codex / Pi Coding Agent 使用
`/helix:propose <feature> <requirement-or-path> --loop`，按顺序执行 Propose → Apply → Archive。
仅入口写法不同；参数、路径、引号与命令适用范围保持一致。`bug-fix` 仅用于未归档的单仓需求。
<!-- helix:commands:end -->
