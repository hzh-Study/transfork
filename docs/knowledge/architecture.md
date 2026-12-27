# 技术栈与架构全景

> 生成时间：2026-12-27
> 扫描角色：init_scan_tech（后端/全栈技术栈与架构）；前端技术细节由后续 frontend-meta 增量合并（见第 5 节占位区块）。

## 1. 技术栈总览

### 1.1 后端（Python / FastAPI）

| 维度 | 技术选型 | 版本 | 说明 |
| :--- | :--- | :--- | :--- |
| 语言 | Python | 3.12 | CI `setup-python` 固定 3.12；ruff `target-version = py312` |
| 依赖管理 | pip + requirements.txt / requirements.lock.txt | - | 直接依赖 `==` 精确钉住；lock 文件含全部传递依赖，`scripts/regen_lock.py` 重生成，`scripts/check-lock-sync.py` 门禁校验同步 |
| Web 框架 | FastAPI | 0.115.12 | 单入口 `backend/app/main.py`（路由 + 模型集中） |
| ASGI 服务器 | Uvicorn (standard) | 0.34.0 | `uvicorn app.main:app --app-dir backend`，默认端口 8000 |
| ORM / 数据访问 | SQLAlchemy (asyncio) | 2.1.10 | `create_async_engine` + `async_sessionmaker` + `pool_pre_ping=True`；混合使用 ORM 映射与 Core `select/update/delete/text` |
| DB 驱动 | aiomysql / PyMySQL | 0.3.2 / 1.1.3 | PyMySQL 被显式钉版（1.2.x `ping(reconnect)` 默认值变更会打断 aiomysql 连接预检） |
| 配置 | pydantic-settings | 2.16.4 | 依赖已声明；当前 `main.py` 主要通过 `os.getenv` 读取环境变量 |
| 安全 / 加密 | cryptography (Fernet) | 51.0.1 | 模型凭证等敏感数据静态加密；密钥来自环境变量 `OFFRESUME_ENCRYPTION_KEY` |
| HTTP 客户端 | httpx | 0.29.0 | 同步/异步 HTTP 调用（含测试中 mock 模型服务） |
| 文档处理 | reportlab / python-docx / pypdf | 5.1.3 / 1.2.0 / 7.4.2 | PDF/DOCX 导出与文本型 PDF 提取 |
| 文件上传 | python-multipart | 0.0.37 | multipart 上传解析 |
| 测试框架 | pytest + pytest-asyncio | 9.2.0 / 1.5.0 | `asyncio_mode = auto`；markers：`slow`、`restart`；`--durations=25` |
| Lint / 格式化 | Ruff | 0.17.8 | 规则集 `E,F,I,N,W`（忽略 E501），line-length 120；`ruff check` + `ruff format --check` 为 CI 门禁 |

### 1.2 前端（Vue 3 / Vite，摘要）

| 维度 | 技术选型 | 版本 | 说明 |
| :--- | :--- | :--- | :--- |
| 语言 | TypeScript | ~5.9.3 | `strict: true`，`vue-tsc --noEmit` 类型检查 |
| 运行时 | Node.js | 22 | CI `setup-node` 固定 node-version 22 |
| UI 框架 | Vue | ^3.5.24 | Composition API + `<script setup>` |
| 构建 | Vite | ^7.2.2 | 根目录 `vite.config.ts`；dev server 127.0.0.1:5173 |
| 路由 | vue-router | ^4.6.3 | - |
| 状态管理 | Pinia | ^3.0.4 | `frontend/src/stores/` |
| 组件库 | Element Plus | ^2.11.8 | 含 Apple 风格主题覆盖（`styles/element-plus-apple.css`） |
| CSS | Tailwind CSS | ^3.4.18 | 与自定义 design tokens/组件样式并存 |
| E2E | Playwright | ^1.56.1 | `frontend/e2e/`，chromium，CI `retries: 2`（本地 0） |
| Lint | ESLint (flat) + typescript-eslint + eslint-plugin-vue | ^10.17.0 / ^8.76.0 / ^10.13.0 | `eslint.config.mjs`，含 e2e 断言预算自定义规则 |

> 前端完整技术细节（构建、结构、样式）见第 5 节占位区块，由 frontend-meta 扫描增量合并。

### 1.3 中间件与基础设施

| 维度 | 技术选型 | 版本 | 用途 |
| :--- | :--- | :--- | :--- |
| 数据库 | MySQL | 8.0 | 唯一持久化存储；本地 `docker-compose.yml`（绑定 127.0.0.1:3306），CI 以 service 容器提供 |
| 连接池 | SQLAlchemy async pool（默认） | - | `pool_pre_ping=True`；Python 侧无独立连接池组件（无 HikariCP/Druid 类） |
| 缓存 | 无 | - | 未检出 Redis / Memcached |
| 消息队列 | 无 | - | 未检出 Kafka/RocketMQ/RabbitMQ；后台工作用进程内 `asyncio.Task`（`spawn_background_task`，见 `main.py`） |
| 搜索引擎 | 无 | - | 未检出 Elasticsearch / Solr |
| 监控 / 可观测 | 无 | - | 未检出 Prometheus / Sentry / SkyWalking / Micrometer；日志经 `app/log_scrub.py` 做进程内脱敏 |
| 容器 | Docker Compose | - | 仅编排 MySQL 8.0 供本地开发；**无 Dockerfile / k8s 配置** |

### 1.4 环境变量与端口约定

| 变量 / 端口 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `DATABASE_URL` | `mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume?charset=utf8mb4` | MySQL 连接串 |
| `OFFRESUME_ENCRYPTION_KEY` | 无（必填） | Fernet 密钥，缺失/非法时启动报错 |
| `OFFRESUME_TASK_TIMEOUT_SECONDS` | `120` | 任务超时配置 |
| `OFFRESUME_RETENTION_DAYS` | `7` | 数据保留天数 |
| `OFFRESUME_PURGE_INTERVAL_MINUTES` | `60` | 进程内定期清理间隔 |
| `MYSQL_DATABASE` / `MYSQL_USER` / `MYSQL_PASSWORD` / `MYSQL_ROOT_PASSWORD` / `MYSQL_PORT` | `offresume` / `offresume` / `offresume` / `change-me-local` / `3306` | docker-compose MySQL 初始化 |
| `API_PROXY_TARGET` | `http://127.0.0.1:8000` | Vite dev 代理与 e2e 真后端指向 |
| 后端端口 | 8000 | `http://127.0.0.1:8000`，健康检查 `/api/health` |
| 前端 dev 端口 | 5173 | Vite dev server（仅监听 127.0.0.1） |
| MySQL 端口 | 3306 | 仅绑定 127.0.0.1 |

## 2. 架构设计

### 2.1 整体架构

**fullstack-separated 单仓双端（前后端分离 + 单体后端）** —— 一个 Git 仓库内包含两个独立可运行端：

- `backend/`：FastAPI 单体应用。单进程、单入口（`backend/app/main.py` 承载全部路由与数据模型），按业务领域拆分为辅助模块（`ats_rules`、`ats_layout`、`export_documents`、`identity`、`job_documents`、`risk_rules`、`template_rules`、`file_import`、`career_extract`、`backup`、`data_crypto`、`log_scrub`、`profile_generate`、`prompt_framework` 等）。**非微服务、非多模块**：无服务发现、无 RPC、无独立部署单元拆分。
- `frontend/`：Vue 3 SPA（views / stores / domain API 封装层 / components / styles），构建与配置位于仓库根（`vite.config.ts`、`tsconfig.json`、`eslint.config.mjs`、根 `package.json` 统一 npm scripts）。
- `docker-compose.yml`：仅为本地开发提供 MySQL 8.0，不承载应用服务。

### 2.2 代码分层

**后端：单入口 + 领域规则模块（非经典三层、非严格 DDD）**

- `main.py`：FastAPI 路由、Pydantic 请求/响应模型、SQLAlchemy 表定义、后台任务编排、启动生命周期迁移——集中在一个文件（项目结构约定即如此声明）。
- `app/*.py`：按业务领域切分的纯规则/编排模块（ATS 检测、导出、身份字段、风险规则、模板校验、备份迁移、日志脱敏、加密等），被 `main.py` 导入调用。
- 数据访问：无独立 Repository 层；路由内直接使用 `SessionFactory`/`AsyncSession` 执行 SQLAlchemy 查询。
- Schema 演进：启动时 `Base.metadata.create_all` + 手写 `CREATE TABLE IF NOT EXISTS` 增量迁移（`migrate_mvp_single_resume`），**无 Alembic**。
- 测试：`backend/tests/`（pytest，含 API/契约/验收用例与 `mock_openai_server.py`）。

**前端：views + Pinia stores + domain API 封装**

- `views/` 页面组件、`stores/`（Pinia）状态、`domain/*-api.ts` 后端接口封装、`components/` 复用组件、`styles/` 设计令牌与样式（加载顺序见 `frontend/src/main.ts` 注释）。
- `frontend/e2e/`：Playwright 浏览器级 E2E（真后端与 Mock API 两套运行方式）。

### 2.3 服务间通信

**无服务间通信（单服务部署）。** 对外通信面为：

- 前端 → 后端：REST over HTTP（JSON + multipart 文件上传）。开发期经 Vite dev proxy 将 `/api` 转发至 `http://127.0.0.1:8000`；e2e 可用 `API_PROXY_TARGET` 切换目标。`frontend/src/domain/` 中各 `*-api.ts` 为统一接口封装层。
- 后端 → 外部：经 httpx 调用外部模型服务（测试中以 `mock_openai_server.py` 模拟）；未检出 RPC 框架（Feign/gRPC/Dubbo 类）与消息队列事件驱动。

## 3. 工程规范

| 规范项 | 工具 | 配置文件 | 说明 |
| :--- | :--- | :--- | :--- |
| CI/CD | GitHub Actions | `.github/workflows/ci.yml` | 4 个 job：`workflow-lint`（actionlint）、`frontend`（Vue 属性保全检查 + Node 22 + lint + build）、`backend`（Python 3.12 + MySQL service：lock 安装 → lock 同步校验 → pip check → ruff check/format → glossary 检查 → compileall → pytest）、`e2e`（Playwright 真后端 + Mock API 双跑，CI retries=2） |
| 依赖锁定 | requirements.lock.txt | `backend/requirements.lock.txt` | 全量传递依赖锁；`scripts/check-lock-sync.py` + `pip check` 门禁 |
| 后端 Lint/格式 | Ruff | `pyproject.toml`（`[tool.ruff]`） | `ruff check backend/` + `ruff format --check backend/`，与 CI 同门禁 |
| 前端 Lint | ESLint flat config | `eslint.config.mjs` | `frontend/src` + `frontend/e2e`；含 e2e 断言预算（timeout 禁内联字面量）自定义规则 |
| 类型检查 | vue-tsc | `tsconfig.json` | `npm run build` 前置 `vue-tsc --noEmit` |
| 词汇表检查 | `scripts/check-glossary-avoid.py` | `GLOSSARY.md`（Avoid 词条） | CI 强制 |
| E2E 契约守卫 | `scripts/check-vue-attrs.py`、`check-e2e-skips.mjs`、`check-playwright-report.mjs` | `scripts/` | Vue e2e 锚点属性保全、skip 检查、报告断言（仅统计 unexpected/failed） |
| E2E 运维 | 隔离库/端口/互斥锁 | `scripts/run-isolated-e2e.mjs`、`scripts/e2e-lock.mjs`、`scripts/e2e-budgets.json` | 裸 `npm run test:e2e` 会清空本地开发库；日常用 `test:e2e:isolated` / `test:e2e:mock` |
| 容器化 | Docker Compose（仅 MySQL） | `docker-compose.yml` | 本地开发数据库；**无应用 Dockerfile / k8s** |
| 测试 | pytest（后端）/ Playwright（前端 E2E） | `pyproject.toml`（pytest 配置）、`playwright.config.ts` | 后端 `backend/tests/`（40+ 用例文件，markers `slow`/`restart`）；E2E `frontend/e2e/`。**覆盖率工具未检出**（无 coverage.py / JaCoCo / Istanbul 配置）→ `-` |

## 4. 关键发现摘要

1. **单体 FastAPI + Vue SPA 前后端分离单仓**：后端单进程无外部队列/缓存，后台任务为进程内 asyncio Task；无微服务通信组件。
2. **MySQL 8.0 是唯一中间件**：本地 compose + CI service 双通道提供；连接层为 SQLAlchemy async 引擎（pool_pre_ping）。
3. **依赖治理严格**：后端直接依赖精确钉版 + 全量 lock + 同步校验门禁；根因注释可追溯（PyMySQL 1.2.x 破坏性变更）。
4. **无监控/追踪/告警体系**：仅有日志脱敏（`log_scrub`），Prometheus/Sentry 等未检出——如需观测能力建设属绿地。
5. **Schema 演进为启动期手写迁移**（create_all + CREATE TABLE IF NOT EXISTS），无 Alembic；迁移回滚用例在 CI 中通过 TRIGGER 注入验证。
6. **CI 四门禁**：workflow lint / frontend（lint+build）/ backend（lint+format+pytest+锁同步）/ e2e（真后端 + mock 双回归）。

## 5. 前端架构（frontend-meta 增量合并）

<!-- helix:frontend-architecture:start -->

### 5.1 前端技术栈总览

| 维度 | 技术选型 | 版本 | 说明 |
| :--- | :--- | :--- | :--- |
| 语言 | TypeScript | ~5.9.3 | `tsconfig.json` `strict: true`；`vue-tsc --noEmit` 类型检查（`npm run build` 前置） |
| 运行时 | Node.js | 22（CI 固定，来源：本文件第 1.1/1.3 节后端扫描） | `package.json` 无 `engines`，README 未声明 → 代码/文档均未找到明确版本要求 |
| UI 框架 | Vue | ^3.5.24 | Composition API + `<script setup>`；`createApp(App).use(Pinia).use(router).use(ElementPlus)` |
| 构建工具 | Vite + @vitejs/plugin-vue | ^7.2.2 / ^6.0.2 | 根目录 `vite.config.ts`（仓库根而非 frontend/ 下） |
| 包管理器 | npm | - | 根 `package-lock.json`（无 yarn.lock / pnpm-lock.yaml）；`frontend/package-lock.json` 为空占位 |
| 路由 | vue-router | ^4.6.3 | `frontend/src/router.ts` |
| 状态管理 | Pinia | ^3.0.4 | `frontend/src/stores/`（7 个 store，camelCase 文件名） |
| 组件库 | Element Plus | ^2.11.8 | 全量注册 `use(ElementPlus)`；含 Apple 风格主题覆盖 `styles/element-plus-apple.css` |
| 样式方案 | Tailwind CSS + 自定义 CSS 设计系统 | ^3.4.18 | Tailwind（`@tailwind base/components/utilities`）+ Apple design tokens（CSS 变量）+ 组件样式；详见 `docs/knowledge/style.md` |
| E2E 测试 | Playwright | ^1.56.1 | `frontend/e2e/`（34 个 spec），chromium；CI retries=2、本地 0 |
| 单元测试 | 未检出 | - | `package.json` 无 vitest/jest；`<!-- TODO: 待确认 -->` |
| Lint | ESLint (flat) + typescript-eslint + eslint-plugin-vue | ^10.17.0 / ^8.76.0 / ^10.13.0 | 根 `eslint.config.mjs`，覆盖 `frontend/src` + `frontend/e2e`；含 e2e 断言预算自定义规则（timeout 禁内联字面量） |
| 格式化 | Prettier 未检出 | - | `package.json` 无 prettier 依赖与脚本 → `<!-- TODO: 待确认 -->` |

<!-- helix:frontend-architecture:end -->
