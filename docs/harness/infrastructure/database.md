# 数据库使用规范

> 技术栈：MySQL 8.0 + SQLAlchemy 2.1.10 (asyncio) + aiomysql 0.3.2（无 MyBatis/HikariCP/PageHelper/Alembic）
> 更新时间：2026-12-27
> 事实来源：`docs/knowledge/database/`、ADR-0003、architecture.md

## 表设计规范

### 关键字段与加密

- 业务表普遍含 `id` 自增主键；**无统一 `is_deleted` 软删除列**——部分表用语义软删（如 `interview_questions.deleted`），删除语义以各表定义为准。
- **正文/敏感列应用级加密**（ADR-0003）：
  - `EncryptedText` → MySQL `TEXT`，密文前缀 `ENC1$`；
  - `EncryptedBytes` → `LONGBLOB`；
  - `model_configs.api_key_ciphertext` 由部署密钥封装，与业务 DEK 分层。
- **硬约束**：新增业务正文列必须走既有加密类型/前缀；禁止明文落库敏感正文（ADR-0003）。

### 命名规范

- 表名/字段名：小写下划线（现状无统一服务前缀，26 表名见 database/index.md）。
- 索引名：遵循 MySQL 惯例 `PRIMARY`、唯一/普通索引；与扫描清单一致。
- 禁止用 MySQL 保留字作字段名（新增列时核对 8.0 保留字）。

### 字符集

- 连接串 `charset=utf8mb4`（DATABASE_URL 默认）。
- 表字符集以 ORM/建表现状为准，与 utf8mb4 对齐；禁止引入无法存 emoji 的字符集。

### 约束

- **禁止 DB 层外键**：模型不声明 `ForeignKey`，关联由应用层维护（database/index.md 证据）。
- 金额：本项目非信贷/支付栈；若出现数值金额，用整数最小单位或 DECIMAL，禁止 FLOAT/DOUBLE（通用安全，非信贷专项）。

## 索引与查询

- 高频 WHERE/JOIN/ORDER 字段应有索引；新增查询前对大表看 EXPLAIN（当前单机 MVP 规模，仍作评审习惯）。
- 禁止无界 `SELECT` 全表拉取进内存做业务过滤（长 TEXT/LONGBLOB 列尤甚，须显式列或分页）。

## 逻辑删除与清理

- 不强制全局软删；任务清理、级联删除按 `domain-model.md` 场景（保留期、备份恢复原子替换）实现。
- 测试清库表清单**唯一事实源**：`backend/tests/conftest.py` 的 `TABLES`（CODING_STANDARDS 4）。

## ORM 规范

- 统一 SQLAlchemy 2.x 风格：`Mapped`/`mapped_column`、`create_async_engine`、`async_sessionmaker`、`pool_pre_ping=True`。
- 禁止裸 PyMySQL/手写同步连接绕过 SessionFactory；参数化查询，禁止字符串拼接 SQL（注入面）。
- 混合使用 ORM 与 Core `select/update/delete/text` 时，新代码优先与邻近模块风格一致，重要路径可测。

## Schema 演进（无 Alembic）

- 启动路径：`Base.metadata.create_all` + `main.py` 内手写 `CREATE TABLE IF NOT EXISTS` / 轻量 `ALTER` 兼容迁移。
- **硬约束（流程）**：改表须同步：
  1. `main.py` 模型与增量迁移；
  2. `docs/knowledge/database/` 扫描认知（下次扫描或手工增量）；
  3. 相关测试与 `conftest.TABLES`；
  4. 若涉敏感列，走 ADR-0003 加密与迁移窗口（423）语义。
- 新增列须默认值或允许 NULL，避免无默认 NOT NULL 打挂存量。

## 连接池

- SQLAlchemy 默认 asyncio 池 + `pool_pre_ping=True`；无独立连接池组件。
- 池大小等参数：`<!-- TODO: 待确认 -->`（当前未在扫描中暴露显式自定义配置；调优时记录实际 env/代码位置）。

## 读写分离

- **无**（单数据源单库）。引入读写分离属架构变更，须先改 architecture/index.md 与本文件。
