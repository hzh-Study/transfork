# 项目约束入口（Harness）

> 唯一根索引。子目录不再放 index（`architecture/index.md` 为架构正文例外）。
> 硬约束须有规范性来源（ADR / CODING_STANDARDS / GLOSSARY / 已确认产品边界）；现状行为只进 knowledge。

## 全局约束摘要（跨域最关键）

> **项目模式: brownfield** —— 评审以现有系统兼容性、影响范围、迁移成本为主。

**后端/跨域硬约束（规范性来源见各叶）：**

1. **单可信使用者实例，无账号/RBAC**（ADR-0001）——禁止未改 ADR 就加多用户隔离。
2. **业务正文信封加密 + API Key 分层封装**（ADR-0003）——新敏感列必须走既有加密，密钥不进日志/源码。
3. **简历版本化解析与过期结构只读**（ADR-0002）——过期结构不得编辑/AI/导出，须重新解析。
4. **隐私外发门禁**——默认不外发；身份信息默认剔除须按次放行（service-boundary + 产品边界）。
5. **术语 Avoid + 依赖钉版 + 后端单入口 main.py**（GLOSSARY / CODING_STANDARDS）——评审打回项与机械门禁并存。

**前端关键约束（brownfield 兼容演进；详见对应叶）：**

1. **API 只经 `domain/*-api.ts`**（invariants/api.md）——View/Store 禁止裸 `fetch`；保持 `apiBase` 与 FastAPI `detail` 错误模式。
2. **状态最小化 + 跨 Store 白名单**（invariants/state.md）——Pinia 7 store 边界清晰；新增跨 store 调用须写入知识/规约。
3. **组件 PascalCase + v-model 对话框契约**（invariants/component.md）——`*View.vue` 对齐 15 路由；共享 Dialog 变更评估全部引用方。
4. **样式走设计系统层**（knowledge/style.md）——令牌不改名不改值；断点只进 `overlays.css`；保留 EP DOM（e2e 依赖）。
5. **构建门禁不可绕过**（infrastructure/build.md / lint.md）——`npm run build` 含 `vue-tsc`；e2e 禁止裸 `test:e2e` 清库。

## 索引

| 文件/目录 | 定位 | 加载时机 |
|-----------|------|----------|
| [invariants/biz.md](invariants/biz.md) | 业务不变量：实例边界、加密、解析过期、术语、外发门禁 | 涉及业务规则、ADR 冲突、文案术语时 |
| [invariants/component.md](invariants/component.md) | 前端组件命名、Props/Emits、分层与复用 | 涉及新增/修改 `.vue` 组件时 |
| [invariants/state.md](invariants/state.md) | Pinia 状态分层、Store 边界、跨 Store 白名单 | 涉及 stores/ 或全局状态时 |
| [invariants/api.md](invariants/api.md) | 前端 fetch 封装、错误/鉴权/缓存/重试边界 | 涉及 domain/*-api 或接口调用时 |
| [architecture/index.md](architecture/index.md) | 架构风格、模块结构、通信、数据源、边界、版本号 | 涉及分层、拆分、通信、数据源、技术版本时 |
| [architecture/layering.md](architecture/layering.md) | 前端 Views→Components→Stores→Domain 分层与依赖方向 | 涉及 frontend 目录/模块边界时 |
| [infrastructure/api.md](infrastructure/api.md) | FastAPI 响应/错误/校验/超时/版本/分页规范 | 涉及新增/修改 HTTP 接口时 |
| [infrastructure/database.md](infrastructure/database.md) | MySQL/SQLAlchemy、加密列、迁移、索引、无 Alembic 流程 | 涉及表结构、迁移、ORM、查询时 |
| [infrastructure/security.md](infrastructure/security.md) | 加密、脱敏、实例锁鉴权、配置与依赖安全 | 涉及密钥、鉴权、敏感数据、依赖升级时 |
| [infrastructure/logging.md](infrastructure/logging.md) | 日志级别、脱敏、任务关联、禁止事项 | 涉及日志、可观测、异常记录时 |
| [infrastructure/build.md](infrastructure/build.md) | Vite/npm scripts、代理、产物与构建边界 | 涉及构建、dev server、打包配置时 |
| [infrastructure/types.md](infrastructure/types.md) | tsconfig strict、any 限制、类型导出约定 | 涉及 TS 类型定义时 |
| [infrastructure/lint.md](infrastructure/lint.md) | ESLint flat 实际规则、无 Prettier 现状、提交规范 | 涉及 lint 规则或代码风格时 |
| [linters/index.md](linters/index.md) | 可执行检查入口说明 | 涉及本地/钩子跑 linter 时 |
| [linters/invariant-check.py](linters/invariant-check.py) | 业务/架构不变量基础检查（Python 3.10+ stdlib） | Apply 前或 CI 自定义门禁调用时 |
| [linters/spec-sync-check.py](linters/spec-sync-check.py) | spec/tasks/verify-report 对齐（warning-only） | 需求阶段产物对账时 |

## 不在本目录

- 运行期测试与双轴评审证据：`docs/specs/active/{feature}/verify-report.md`（Apply/Archive 执行）。
- 无独立 `quality-gates/` 目录。
- 无 `amt.md`/`txn.md`：非信贷/支付项目。
- 无 `cache.md`/`mq.md`/`concurrency.md`：未用 Redis/MQ，且非 Java 栈。

## 加载协议

实现/评审前按任务范围加载本索引相关叶子 + `docs/knowledge/index.md` 对应叶子；完整协议见宿主入口「Agent 工作规则」与插件 `reference/loading-protocol.md`。
