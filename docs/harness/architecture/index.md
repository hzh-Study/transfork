# 架构约束

> 依据：`docs/knowledge/architecture.md`、`domain-model.md`、`service-boundary.md`、ADR-0001～0003、`CODING_STANDARDS.md`。
> 扫描描述的是当前行为；标「硬约束」的条目有规范性来源。

## 架构风格

- **形态**：fullstack-separated 单仓双端；**后端 FastAPI 单体**（非微服务、非多模块部署单元）。
- **部署**：单进程 uvicorn（默认 8000）；`docker-compose.yml` 仅编排本地 MySQL 8.0，**无应用 Dockerfile / k8s**。
- **集群角色**：无集群角色区分；多副本/高可用非当前架构目标。
- **硬约束**：
  - 无服务发现、无 RPC 框架、无消息队列（ADR/边界一致）；不得为「解耦」引入未确认的微服务拆分而不改本文件与 ADR。
  - 后端单入口约定：路由与 Pydantic 模型、SQLAlchemy 表定义集中于 `backend/app/main.py`（`CODING_STANDARDS.md` 判断规则 3；拆分前先改 CLAUDE.md 与该条）。

## 模块/包结构

| 路径 | 职责 |
|------|------|
| `backend/app/main.py` | FastAPI 路由、请求/响应模型、表定义、后台任务、生命周期迁移 |
| `backend/app/*.py` | 领域规则/编排：`ats_rules`、`ats_layout`、`export_documents`、`identity`、`job_documents`、`risk_rules`、`template_rules`、`file_import`、`career_extract`、`backup`、`data_crypto`、`log_scrub`、`profile_generate` 等 |
| `backend/tests/` | pytest API/契约/验收；清库表清单唯一事实源 `conftest.TABLES` |
| `frontend/src/views/` | 页面组件 |
| `frontend/src/stores/` | Pinia stores |
| `frontend/src/domain/*-api.ts` | 后端 REST 封装层 |
| `frontend/src/components/`、`styles/` | 复用组件与设计令牌 |
| `frontend/e2e/` | Playwright（真后端 / Mock 两套） |

- 数据访问无独立 Repository 层：路由内直接 `SessionFactory`/`AsyncSession`。
- Schema：启动 `Base.metadata.create_all` + 手写增量迁移，**无 Alembic**。

## 服务间通信

- **无服务间 RPC/MQ**。对外通信面：
  - 前端 → 后端：REST + SSE（`/api/*`）；dev 经 Vite 代理至 `http://127.0.0.1:8000`（`API_PROXY_TARGET`）。
  - 后端 → 外部：httpx 调用用户自配 OpenAI 兼容模型服务；测试用 `mock_openai_server.py`。
- 端口：后端 8000、前端 dev 5173、MySQL 3306（均绑定 127.0.0.1）。
- **硬约束**：不得引入未在 service-meta 中声明的下游业务服务依赖；新增外发须过隐私门禁（见 invariants/biz.md INV-BIZ-05）。

## 数据源约束

- **单数据源** MySQL `offresume`；`DATABASE_URL` 默认 `mysql+aiomysql://...@127.0.0.1:3306/offresume?charset=utf8mb4`。
- SQLAlchemy async 引擎，`pool_pre_ping=True`；无读写分离、无分库分表。
- DB 层无外键；关联由应用层维护（级联删除/清理在代码中）。
- 本服务是 26 张业务表的**唯一业务写入方**（见 service-meta `owned_data`）。
- **硬约束**：新表/新列须同步 `docs/knowledge/database/` 认知路径与加密策略（正文列走 ADR-0003）；测试清库清单只从 `backend/tests/conftest.py` 的 `TABLES` 导入（CODING_STANDARDS 4）。

## 服务边界

**负责**：
- 简历版本全生命周期、AI 任务编排与结果固化、职业档案、实例安全与备份、本地 ATS/风险检测、求职文档与面试准备、身份资料与自定义模板。

**不负责**（service-boundary.md）：
- 账号体系与角色权限；持有模型服务；跨服务编排；默认外发数据。

## 技术栈版本

| 组件 | 版本 |
|------|------|
| Python | 3.12（CI / ruff target py312） |
| FastAPI | 0.115.12 |
| Uvicorn | 0.34.0 |
| SQLAlchemy | 2.1.10 (asyncio) |
| aiomysql / PyMySQL | 0.3.2 / 1.1.3（PyMySQL 钉版原因见 architecture.md） |
| cryptography (Fernet) | 51.0.1 |
| httpx | 0.29.0 |
| pytest / pytest-asyncio | 9.2.0 / 1.5.0 |
| Ruff | 0.17.8 |
| MySQL | 8.0 |
| Vue / Vite / TS | ^3.5.24 / ^7.2.2 / ~5.9.3 |
| Node（CI） | 22 |

- 后端直接依赖 `==` 精确钉版 + `requirements.lock.txt` + `scripts/check-lock-sync.py` 门禁（CODING_STANDARDS 1）。
