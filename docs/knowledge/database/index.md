# 数据模型清单

> 生成时间：2026-12-27
> 数据表总数：26 张

## 0. 扫描结论与持久化证据

- **持久化证据**：`backend/app/main.py` 中 SQLAlchemy 2.x async ORM（`DeclarativeBase` + `Mapped`/`mapped_column`，26 个 `__tablename__`）；`create_async_engine` + `DATABASE_URL`（默认 `mysql+aiomysql://...@127.0.0.1:3306/offresume`）；`Base.metadata.create_all` 建表（main.py:1107）；`docker-compose.yml` MySQL 8.0；`backend/requirements.txt` 含 `sqlalchemy[asyncio]==2.1.10`、`aiomysql==0.3.2`、`pymysql==1.1.3`。
- **无独立 DDL/migration SQL 文件**：schema 以 ORM 定义为权威，另有 main.py 内嵌的轻量 `ALTER TABLE` 兼容迁移（如 ats_records 加 source_kind 列）。
- **分库分表**：无（未发现 ShardingSphere 或自定义路由）。
- **多数据源**：无（单一 default 数据源，MySQL `offresume` 库）。
- **外键约束**：模型未声明 `ForeignKey`，表间关系均为应用层逻辑外键（代码中级联删除/清理），DB 层无 FK 约束。
- **字段加密**：大量正文列使用 `EncryptedText`（impl=`Text` → MySQL `TEXT`）/ `EncryptedBytes`（impl=`LargeBinary(20MB)` → MySQL `LONGBLOB`）应用级字段加密（ADR-0003），下表按底座类型标注。

## 1. 表清单总览

| 序号 | 表名 | 中文名称 | 核心字段 | 分库分表 | 数据源 | 所属模块 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | instance_lock | 实例锁单行表 | id, password_salt, password_hash, data_key_wrapped, data_migration_status | 无 | default | 系统实例 |
| 2 | model_configs | 模型配置表 | id, name, base_url, api_key_ciphertext, model_name, is_selected, config_revision | 无 | default | 系统配置 |
| 3 | custom_templates | 自定义模板表 | id, name, optimization_rules, keyword_preferences, expression_style, format_version, enabled | 无 | default | 系统配置 |
| 4 | identity_fields | 身份资料字段表 | id, kind, label, value | 无 | default | 系统配置 |
| 5 | current_resume | MVP 遗留单简历表 | id, raw_text, parsed_json, parse_status, raw_revision, structure_revision | 无 | default | 简历版本（遗留） |
| 6 | resume_versions | 简历版本表 | id, name, job_category, is_selected, raw_text, parsed_json, parse_status, raw_revision, structure_revision | 无 | default | 简历版本 |
| 7 | resume_edit_history | 简历修改历史表 | id, resume_id, structure_revision, summary, state_json | 无 | default | 简历版本 |
| 8 | resume_source_files | 简历导入源文件表 | id, resume_id, filename, content_type, size, content | 无 | default | 简历版本 |
| 9 | job_targets | 岗位目标表 | id, resume_id, position_name, jd, company | 无 | default | 简历版本 |
| 10 | generation_tasks | 生成任务表 | id, task_type, resume_id, status, config_id, config_revision, input_snapshot, terminal_at, job_target_id | 无 | default | 生成任务 |
| 11 | diagnosis_records | 诊断记录表 | id, task_id, resume_id, raw_revision, structure_revision, diagnosis_json, config_revision | 无 | default | 生成任务 |
| 12 | matching_records | 匹配记录表 | id, task_id, resume_id, job_target_id, target_snapshot, matching_json | 无 | default | 生成任务 |
| 13 | optimization_records | 优化记录表 | id, task_id, resume_id, operation_type, output_text, suggestion_states, job_target_id | 无 | default | 生成任务 |
| 14 | ats_records | ATS 检测记录表 | id, resume_id, input_snapshot, analysis_json, source_kind, remediation_states | 无 | default | 检测记录 |
| 15 | risk_records | 风险检测记录表 | id, resume_id, input_snapshot, rule_version, results_json, finding_states | 无 | default | 检测记录 |
| 16 | career_entries | 职业档案条目表 | id, entry_type, status, revision, title, body, org, tags | 无 | default | 职业档案 |
| 17 | career_entry_history | 条目修改历史表 | id, entry_id, summary, state_json | 无 | default | 职业档案 |
| 18 | career_entry_sources | 条目来源关系表 | id, entry_id, resume_id, source_name, source_status | 无 | default | 职业档案 |
| 19 | career_entry_references | 条目引用关系表 | id, entry_id, ref_kind, ref_id, ref_status | 无 | default | 职业档案 |
| 20 | career_extract_candidates | 简历提取候选表 | id, resume_id, origin, entry_type, state, title, body, source_text | 无 | default | 职业档案 |
| 21 | job_documents | 求职文档表 | id, task_id, resume_id, doc_type, title, input_snapshot, raw_output, content, verify_states | 无 | default | 求职文档 |
| 22 | job_document_history | 求职文档编辑历史表 | id, document_id, summary, state_json | 无 | default | 求职文档 |
| 23 | interview_records | 面试准备记录表 | id, task_id, resume_id, input_snapshot, target_snapshot, advice_original, advice_current, status | 无 | default | 面试准备 |
| 24 | interview_questions | 面试题目槽位表 | id, record_id, category, order_index, deleted, current_version_id | 无 | default | 面试准备 |
| 25 | interview_question_versions | 面试题目版本表 | id, question_id, seq, source, content | 无 | default | 面试准备 |
| 26 | interview_edit_history | 面试记录编辑历史表 | id, record_id, question_id, action, summary, restore_state | 无 | default | 面试准备 |

## 2. 表字段详情

### 2.1 instance_lock（实例锁单行表）

单行表（id 固定为 1）：实例密码校验材料与实例设置；data_key_wrapped 为实例密码派生 KEK 封装的字段数据密钥（信封加密）。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | - | 主键（固定 1，非自增） | - |
| password_salt | varchar(64) | 否 | - | 密码盐 | - |
| password_hash | text | 否 | - | 密码哈希 | - |
| idle_timeout_minutes | int | 否 | 默认空闲超时分钟数 | 空闲锁定超时（分钟） | - |
| data_key_wrapped | text | 是 | NULL | KEK 封装的字段数据密钥 | - |
| data_migration_status | varchar(16) | 否 | migrating | 存量业务列加密迁移进度 | migrating:迁移未完成、done:迁移完成 |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.2 model_configs（模型配置表）

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| name | text(EncryptedText) | 否 | - | 配置名称（密文） | - |
| base_url | text(EncryptedText) | 否 | - | 模型服务地址（密文） | - |
| api_key_ciphertext | text | 否 | - | API Key 密文（部署密钥 Fernet，与字段密文不同层） | - |
| model_name | text(EncryptedText) | 否 | - | 模型名（密文） | - |
| is_selected | boolean | 否 | false | 是否当前选中配置 | - |
| config_revision | int | 否 | 1 | 配置修订号 | - |
| consented_base_url | text(EncryptedText) | 是 | NULL | 用户确认过的 base_url（密文） | - |
| connectivity_tested_at | varchar(40) | 是 | NULL | 最近连通性测试时间（ISO 字符串） | - |
| connectivity_ok | boolean | 是 | NULL | 最近连通性测试结果 | - |
| api_key_reconfigure_required | boolean | 否 | false | 恢复后 API Key 需重新配置标记 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.3 custom_templates（自定义模板表）

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| name | text(EncryptedText) | 否 | - | 模板名称（密文） | - |
| optimization_rules | text(EncryptedText) | 否 | - | 优化规则 JSON 数组字符串（密文） | - |
| keyword_preferences | text(EncryptedText) | 否 | - | 关键词偏好（密文） | - |
| expression_style | text(EncryptedText) | 否 | - | 表达风格（密文） | - |
| format_version | varchar(16) | 否 | 1 | 格式兼容版本（明文枚举） | <!-- TODO: 待确认 -->（当前仅见默认 "1"） |
| enabled | boolean | 否 | true | 是否可被任务选择 | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |
| updated_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 更新时间（写入时刷新） | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.4 identity_fields（身份资料字段表）

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | - | 主键ID | - |
| kind | varchar(32) | 否 | - | 字段类别 | name:姓名、phone:电话、email:邮箱、address:住址、other:其他 |
| label | varchar(64) | 是 | NULL | kind=other 时的自定义名称 | - |
| value | text(EncryptedText) | 否 | - | 字段值（直接身份信息，密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |
| updated_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 更新时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.5 current_resume（MVP 遗留单简历表）

仅 V1 启动迁移读取；迁移成功后行被移走，不再写入。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| raw_text | text(EncryptedText) | 否 | - | 原始简历文本（密文） | - |
| parsed_json | text(EncryptedText) | 是 | NULL | 结构化解析结果 JSON（密文） | - |
| parse_status | varchar(24) | 否 | not_parsed | 解析状态 | not_parsed:未解析、parsed:已解析、parse_failed:解析失败 |
| parse_error | text(EncryptedText) | 是 | NULL | 解析错误信息（密文） | - |
| raw_revision | int | 否 | 1 | 原文版本号 | - |
| structure_revision | int | 否 | 1 | 结构版本号 | - |
| parsed_from_raw_revision | int | 否 | 0 | 解析所基于的原文版本 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.6 resume_versions（简历版本表）

独立拥有原文、结构化解析状态与版本元数据（ADR-0002 三版本字段随行）。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| name | text(EncryptedText) | 否 | - | 版本名称（密文） | - |
| job_category | varchar(40) | 是 | NULL | 版本默认岗位类别 | 前端开发、后端开发、产品经理、运营、设计、市场、人事行政、通用 |
| target_role | text(EncryptedText) | 是 | NULL | 目标角色（密文） | - |
| industry | text(EncryptedText) | 是 | NULL | 目标行业（密文） | - |
| company | text(EncryptedText) | 是 | NULL | 目标公司（密文） | - |
| is_selected | boolean | 否 | false | 是否当前选中版本 | - |
| raw_text | text(EncryptedText) | 否 | "" | 原始简历文本（密文） | - |
| parsed_json | text(EncryptedText) | 是 | NULL | 结构化解析结果 JSON（密文） | - |
| parse_status | varchar(24) | 否 | not_parsed | 解析状态 | not_parsed:未解析、parsed:已解析、parse_failed:解析失败 |
| parse_error | text(EncryptedText) | 是 | NULL | 解析错误信息（密文） | - |
| raw_revision | int | 否 | 1 | 原文版本号 | - |
| structure_revision | int | 否 | 1 | 结构版本号 | - |
| parsed_from_raw_revision | int | 否 | 0 | 解析所基于的原文版本 | - |
| profile_source_snapshot | text(EncryptedText) | 是 | NULL | 档案生成来源快照（创建时只读固化，密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |
| updated_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 更新时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.7 resume_edit_history（简历修改历史表）

同一简历版本内每次结构化实际写入后的完整状态快照；随所属版本级联删除。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| resume_id | int | 否 | - | 所属简历版本ID（逻辑外键 → resume_versions.id） | - |
| structure_revision | int | 否 | - | 写入后的结构版本 | - |
| summary | text(EncryptedText) | 否 | - | 修改摘要（密文） | - |
| state_json | text(EncryptedText) | 否 | - | 完整结构化状态快照（sections + unrecognizedSegments，密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_resume_edit_history_resume_id | 普通索引 | resume_id | 按简历版本查历史 |

---

### 2.8 resume_source_files（简历导入源文件表）

用户明确选择保留时才持久化，随所属版本级联删除。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| resume_id | int | 否 | - | 所属简历版本ID（唯一，逻辑外键 → resume_versions.id） | - |
| filename | text(EncryptedText) | 否 | - | 文件名（密文） | - |
| content_type | varchar(100) | 否 | application/octet-stream | MIME 类型 | - |
| size | int | 否 | - | 文件字节数 | - |
| content | lonblob(EncryptedBytes) | 否 | - | 文件内容（字段级加密，上限 20MB → LONGBLOB） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| uq_resume_source_files_resume_id | 唯一索引 | resume_id | 一份版本至多保留一个源文件 |

---

### 2.9 job_targets（岗位目标表）

简历版本的子概念：职位名称、JD 与可选招聘公司；无全局"当前目标"。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| resume_id | int | 否 | - | 所属简历版本ID（逻辑外键 → resume_versions.id） | - |
| position_name | text(EncryptedText) | 否 | - | 职位名称（密文） | - |
| jd | text(EncryptedText) | 否 | - | 职位描述 JD（密文） | - |
| company | text(EncryptedText) | 是 | NULL | 招聘公司（密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |
| updated_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 更新时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.10 generation_tasks（生成任务表）

所有生成类任务的统一任务表；进入可清理终态时写 terminal_at，7 日保留期清理。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | varchar(64) | 否 | - | 主键ID（UUID/雪花字符串） | - |
| task_type | varchar(64) | 否 | - | 任务类型 | entry_optimization:条目优化、full_resume_polish:全文润色、resume_diagnosis:简历诊断、job_matching:岗位匹配、targeted_optimization:岗位定向优化、job_document:求职文档生成、interview_preparation:面试准备 |
| resume_id | int | 是 | NULL | 关联简历版本ID（逻辑外键 → resume_versions.id） | - |
| status | varchar(32) | 否 | created | 任务状态 | created:已创建、running:运行中、succeeded:成功、failed:失败、cancelled:已取消、timeout:超时、result_deleted:结果已删除 |
| raw_revision | int | 否 | - | 发起时原文版本 | - |
| config_id | int | 否 | - | 所用模型配置ID（逻辑外键 → model_configs.id） | - |
| config_revision | int | 否 | - | 发起时配置修订号 | - |
| input_snapshot | text(EncryptedText) | 否 | - | 输入快照（密文） | - |
| operation_params | text(EncryptedText) | 否 | - | 任务参数（密文） | - |
| output_text | text(EncryptedText) | 是 | NULL | 输出正文（密文） | - |
| error_category | varchar(128) | 是 | NULL | 失败原因分类 | <!-- TODO: 待确认 -->（自由文案，如"生成任务超时"、"模型配置已删除"等） |
| record_json | text(EncryptedText) | 是 | NULL | 结果记录 JSON（密文） | - |
| result_deleted_at | varchar(40) | 是 | NULL | 结果删除时间（清理判定基准） | - |
| terminal_at | varchar(40) | 是 | NULL | 进入终态时间（保留期起算点） | - |
| job_target_id | int | 是 | NULL | 匹配/定向优化绑定岗位目标（逻辑外键 → job_targets.id） | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.11 diagnosis_records（诊断记录表）

一次成功简历诊断的独立记录；输入与诊断结果快照不可变。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | varchar(64) | 否 | - | 主键ID | - |
| task_id | varchar(64) | 否 | - | 来源任务ID（逻辑外键 → generation_tasks.id） | - |
| resume_id | int | 是 | NULL | 简历版本ID（逻辑外键 → resume_versions.id） | - |
| raw_revision | int | 否 | - | 创建时原文版本 | - |
| structure_revision | int | 否 | - | 创建时结构版本 | - |
| input_snapshot | text(EncryptedText) | 否 | - | 外发输入快照（密文） | - |
| diagnosis_json | text(EncryptedText) | 否 | - | 诊断结果 JSON（密文） | - |
| config_revision | int | 否 | - | 创建时配置修订号 | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.12 matching_records（匹配记录表）

一次成功岗位匹配分析的独立记录；含岗位目标快照与 job_target_id 绑定列（级联发现）。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | varchar(64) | 否 | - | 主键ID | - |
| task_id | varchar(64) | 否 | - | 来源任务ID（逻辑外键 → generation_tasks.id） | - |
| resume_id | int | 是 | NULL | 简历版本ID（逻辑外键 → resume_versions.id） | - |
| job_target_id | int | 否 | - | 岗位目标ID（逻辑外键 → job_targets.id） | - |
| raw_revision | int | 否 | - | 创建时原文版本 | - |
| structure_revision | int | 否 | - | 创建时结构版本 | - |
| input_snapshot | text(EncryptedText) | 否 | - | 外发输入快照（密文） | - |
| target_snapshot | text(EncryptedText) | 否 | - | 岗位目标快照（密文） | - |
| matching_json | text(EncryptedText) | 否 | - | 匹配结果 JSON（密文） | - |
| config_revision | int | 否 | - | 创建时配置修订号 | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.13 optimization_records（优化记录表）

优化结果记录；建议处理状态独立存 suggestion_states，原始内容不可变。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | varchar(64) | 否 | - | 主键ID | - |
| task_id | varchar(64) | 否 | - | 来源任务ID（逻辑外键 → generation_tasks.id） | - |
| resume_id | int | 是 | NULL | 简历版本ID（逻辑外键 → resume_versions.id） | - |
| operation_type | varchar(64) | 否 | - | 优化操作类型 | entry_optimization:条目优化、full_resume_polish:全文润色、targeted_optimization:岗位定向优化 |
| raw_revision | int | 否 | - | 创建时原文版本 | - |
| input_snapshot | text(EncryptedText) | 否 | - | 输入快照（密文） | - |
| output_text | text(EncryptedText) | 否 | - | 优化输出正文（密文） | - |
| config_revision | int | 否 | - | 创建时配置修订号 | - |
| structure_revision | int | 否 | 1 | 创建时结构版本 | - |
| suggestion_states | text(EncryptedText) | 是 | NULL | 建议处理状态 JSON：suggestion_id → {state, decided_at}（密文） | - |
| applied_structure_revision | int | 是 | NULL | 本记录最近写入后的结构版本 | - |
| job_target_id | int | 是 | NULL | 定向优化绑定岗位目标（逻辑外键 → job_targets.id；其余为 NULL） | - |
| target_snapshot | text(EncryptedText) | 是 | NULL | 创建时岗位目标快照（密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |

---

### 2.14 ats_records（ATS 检测记录表）

一次本地 ATS 检测结果；四维评分与整改建议存 analysis_json，整改状态存 remediation_states。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | varchar(64) | 否 | - | 主键ID | - |
| resume_id | int | 否 | - | 简历版本ID（逻辑外键 → resume_versions.id） | - |
| raw_revision | int | 否 | - | 检测时原文版本 | - |
| structure_revision | int | 否 | - | 检测时结构版本 | - |
| input_snapshot | text(EncryptedText) | 否 | - | 检测输入快照（无原文，密文） | - |
| analysis_json | text(EncryptedText) | 否 | - | 分析结果 JSON（四维评分/依据/整改建议，密文） | - |
| source_kind | varchar(20) | 否 | text_only | 版式来源类型 | text_only:仅文本、retained:保留源文件、temp:本次临时文件 |
| source_name | text(EncryptedText) | 是 | NULL | 版式来源文件名（密文） | - |
| source_fingerprint | varchar(200) | 是 | NULL | 版式来源文件指纹 | - |
| remediation_states | text(EncryptedText) | 是 | NULL | 整改处理状态 JSON：remediation_id → {state, decided_at}（密文） | - |
| applied_structure_revision | int | 是 | NULL | 最近整改写入后的结构版本 | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_ats_records_resume_id | 普通索引 | resume_id | 按简历版本查检测记录 |

---

### 2.15 risk_records（风险检测记录表）

一次本地风险检测结果；六类规则结果存 results_json，用户处理状态存 finding_states。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | varchar(64) | 否 | - | 主键ID | - |
| resume_id | int | 否 | - | 简历版本ID（逻辑外键 → resume_versions.id） | - |
| raw_revision | int | 否 | - | 检测时原文版本 | - |
| structure_revision | int | 否 | - | 检测时结构版本 | - |
| input_snapshot | text(EncryptedText) | 否 | - | 检测输入快照（无原文，密文） | - |
| rule_version | varchar(40) | 否 | - | 规则版本（升级不改写旧记录） | - |
| results_json | text(EncryptedText) | 否 | - | 六类规则结果与等级合计 JSON（密文） | - |
| finding_states | text(EncryptedText) | 是 | NULL | 用户处理状态 JSON：finding_id → {state, note, decided_at}（密文；state 含 已核实/计划修改/忽略） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_risk_records_resume_id | 普通索引 | resume_id | 按简历版本查风险记录 |

---

### 2.16 career_entries（职业档案条目表）

独立于简历版本长期维护的职业事实；只有已核实条目可供生成类任务选择。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| entry_type | varchar(40) | 否 | - | 条目类型 | work_experience:工作经历、project_experience:项目经历、skill:技能、certificate:证书、award:奖项、education:教育经历 |
| status | varchar(20) | 否 | draft | 条目状态 | draft:草稿、pending:待确认、verified:已核实 |
| revision | int | 否 | 1 | 并发编辑版本校验号（每次写入 +1） | - |
| title | text(EncryptedText) | 是 | NULL | 标题（密文） | - |
| body | text(EncryptedText) | 是 | NULL | 正文（密文） | - |
| time_start | text(EncryptedText) | 是 | NULL | 起始时间（密文） | - |
| time_end | text(EncryptedText) | 是 | NULL | 结束时间（密文） | - |
| org | text(EncryptedText) | 是 | NULL | 组织/机构（密文） | - |
| tags | text(EncryptedText) | 是 | NULL | 标签 JSON 数组（密文） | - |
| source_note | text(EncryptedText) | 是 | NULL | 来源说明（密文） | - |
| evidence | text(EncryptedText) | 是 | NULL | 证据/依据（密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |
| updated_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 更新时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_career_entries_entry_type | 普通索引 | entry_type | 按类型筛选 |
| ix_career_entries_status | 普通索引 | status | 按状态筛选 |

---

### 2.17 career_entry_history（条目修改历史表）

每次实际写入保存完整状态快照，可查看与恢复。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| entry_id | int | 否 | - | 所属条目ID（逻辑外键 → career_entries.id） | - |
| summary | text(EncryptedText) | 否 | - | 修改摘要（密文） | - |
| state_json | text(EncryptedText) | 否 | - | 条目完整状态快照（内容字段 + 状态，密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_career_entry_history_entry_id | 普通索引 | entry_id | 按条目查历史 |

---

### 2.18 career_entry_sources（条目来源关系表）

条目取自哪份简历；来源简历删除后本行保留并标记 source_status='deleted'。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| entry_id | int | 否 | - | 所属条目ID（逻辑外键 → career_entries.id） | - |
| resume_id | int | 是 | NULL | 来源简历版本ID（逻辑外键 → resume_versions.id；可空） | - |
| source_name | text(EncryptedText) | 是 | NULL | 来源简历名称快照（密文） | - |
| note | text(EncryptedText) | 是 | NULL | 用户补充说明（密文） | - |
| source_status | varchar(20) | 否 | active | 来源状态 | active:有效、deleted:来源简历已删除 |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_career_entry_sources_entry_id | 普通索引 | entry_id | 按条目查来源 |
| ix_career_entry_sources_resume_id | 普通索引 | resume_id | 按来源简历查 |

---

### 2.19 career_entry_references（条目引用关系表）

简历版本/生成记录引用了哪条档案条目；条目变化只标记来历状态，不改写成品快照。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| entry_id | int | 否 | - | 被引用条目ID（逻辑外键 → career_entries.id） | - |
| ref_kind | varchar(30) | 否 | - | 引用方类型 | resume:简历版本、generation_record:生成记录 |
| ref_id | varchar(64) | 否 | - | 引用方ID（统一存字符串） | - |
| ref_label | text(EncryptedText) | 是 | NULL | 被引用方名称快照（密文） | - |
| ref_status | varchar(30) | 否 | active | 引用状态 | active:有效、source_modified:条目已修改、source_deleted:条目已删除 |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |
| updated_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 更新时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_career_entry_references_entry_id | 普通索引 | entry_id | 按条目查引用 |
| ix_career_entry_references_ref_id | 普通索引 | ref_id | 按引用方查 |

---

### 2.20 career_extract_candidates（简历提取候选表）

从结构化简历本地提取的暂存行；未确认候选不是档案条目；新一次提取重置整批。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| resume_id | int | 否 | - | 来源简历版本ID（逻辑外键 → resume_versions.id） | - |
| origin | varchar(20) | 否 | - | 候选来源 | structured:结构化来源、unrecognized:未识别内容 |
| entry_type | varchar(40) | 是 | NULL | 六种档案主类型之一；未归类为 NULL（确认前须用户指定） | 同 career_entries.entry_type |
| state | varchar(20) | 否 | active | 候选状态 | active:未确认、confirmed:已确认、discarded:已放弃 |
| title | text(EncryptedText) | 是 | NULL | 标题（密文） | - |
| body | text(EncryptedText) | 是 | NULL | 正文（密文） | - |
| time_start | text(EncryptedText) | 是 | NULL | 起始时间（密文） | - |
| time_end | text(EncryptedText) | 是 | NULL | 结束时间（密文） | - |
| org | text(EncryptedText) | 是 | NULL | 组织/机构（密文） | - |
| tags | text(EncryptedText) | 是 | NULL | 标签 JSON 数组（密文） | - |
| source_note | text(EncryptedText) | 是 | NULL | 来源说明（密文） | - |
| source_text | text(EncryptedText) | 是 | NULL | 提取来源片段快照（与可编辑正文分离，密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |
| updated_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 更新时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_career_extract_candidates_resume_id | 普通索引 | resume_id | 按来源简历查候选 |
| ix_career_extract_candidates_state | 普通索引 | state | 按候选状态查 |

---

### 2.21 job_documents（求职文档表）

求职文档生成记录；正文可编辑、原始模型结果不可变；删除级联快照/原始结果/历史。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | varchar(64) | 否 | - | 主键ID | - |
| task_id | varchar(64) | 是 | NULL | 生成任务ID（逻辑外键 → generation_tasks.id；复制件无任务） | - |
| resume_id | int | 是 | NULL | 所属简历版本ID（逻辑外键 → resume_versions.id；通用文档为 NULL） | - |
| doc_type | varchar(40) | 否 | - | 文档类型 | cover_letter:求职信、application_email:申请邮件、hr_message:HR 沟通话术、self_intro:自我介绍 |
| title | text(EncryptedText) | 否 | - | 标题（密文） | - |
| purpose | text(EncryptedText) | 是 | NULL | 用途说明（密文） | - |
| input_snapshot | text(EncryptedText) | 否 | - | 输入快照（结构化输入 + outbound_text + 身份过滤结果，密文） | - |
| raw_output | text(EncryptedText) | 否 | - | 模型原始生成结果 JSON（不可变，密文） | - |
| content | text(EncryptedText) | 否 | - | 当前可编辑正文（初始 = 模型 document，密文） | - |
| operation_params | text(EncryptedText) | 否 | - | 生成参数（密文；重试复制同一份） | - |
| target_snapshot | text(EncryptedText) | 是 | NULL | 岗位目标快照 JSON；通用文档为 NULL（密文） | - |
| raw_revision | int | 是 | NULL | 创建时原文版本 | - |
| structure_revision | int | 是 | NULL | 创建时结构版本 | - |
| verify_states | text(EncryptedText) | 是 | NULL | 需核实标记处理状态 JSON：marker_id → {state, decided_at}（密文） | - |
| current_history_id | int | 是 | NULL | 当前选定版本（编辑历史行 id，逻辑外键 → job_document_history.id） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |
| updated_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 更新时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_job_documents_task_id | 普通索引 | task_id | 按任务查文档 |
| ix_job_documents_resume_id | 普通索引 | resume_id | 按简历版本查文档 |
| ix_job_documents_doc_type | 普通索引 | doc_type | 按文档类型筛选 |

---

### 2.22 job_document_history（求职文档编辑历史表）

每次内容/标题写入保存完整状态快照，可查看、选定与恢复。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| document_id | varchar(64) | 否 | - | 所属文档ID（逻辑外键 → job_documents.id） | - |
| summary | text(EncryptedText) | 否 | - | 修改摘要（密文） | - |
| state_json | text(EncryptedText) | 否 | - | 版本完整状态 {content, title, purpose}（密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_job_document_history_document_id | 普通索引 | document_id | 按文档查历史 |

---

### 2.23 interview_records（面试准备记录表）

一次面试准备生成记录；用户编辑只改 advice_current，历史可恢复；随记录删除级联清理题目/版本/历史。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | varchar(64) | 否 | - | 主键ID | - |
| task_id | varchar(64) | 否 | - | 来源任务ID（逻辑外键 → generation_tasks.id） | - |
| resume_id | int | 否 | - | 简历版本ID（逻辑外键 → resume_versions.id） | - |
| raw_revision | int | 否 | - | 创建时原文版本 | - |
| structure_revision | int | 否 | - | 创建时结构版本 | - |
| input_snapshot | text(EncryptedText) | 否 | - | 输入快照（含 final_text、所选资料、身份过滤结果，密文） | - |
| target_snapshot | text(EncryptedText) | 是 | NULL | 岗位目标快照（可空 = 通用面试准备，密文） | - |
| generation_params | text(EncryptedText) | 否 | - | 生成参数（密文） | - |
| advice_original | text(EncryptedText) | 是 | NULL | 原始模型建议（不可变，密文） | - |
| advice_current | text(EncryptedText) | 是 | NULL | 当前建议正文（用户编辑落点，密文） | - |
| status | varchar(20) | 否 | organizing | 准备进度（用户管理） | generating:生成中、organizing:待整理、ready:已准备 |
| config_id | int | 否 | - | 所用模型配置ID（逻辑外键 → model_configs.id） | - |
| config_revision | int | 否 | - | 创建时配置修订号 | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_interview_records_resume_id | 普通索引 | resume_id | 按简历版本查面试记录 |

---

### 2.24 interview_questions（面试题目槽位表）

同一道题的全部版本挂在本行下；删除为软删除（历史可恢复）。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| record_id | varchar(64) | 否 | - | 所属面试记录ID（逻辑外键 → interview_records.id） | - |
| category | varchar(40) | 否 | - | 问题类别 | resume_followup:简历经历追问、behavioral:行为面试、professional:岗位专业问题、general:通用问题 |
| order_index | int | 否 | - | 排序序号 | - |
| deleted | boolean | 否 | false | 软删除标记 | - |
| current_version_id | int | 是 | NULL | 当前选定版本ID（逻辑外键 → interview_question_versions.id） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_interview_questions_record_id | 普通索引 | record_id | 按记录查题目 |

---

### 2.25 interview_question_versions（面试题目版本表）

source=model 为原始模型输出（不可变），user_edit 为用户编辑；单题重生成不覆盖用户编辑。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| question_id | int | 否 | - | 所属题目槽位ID（逻辑外键 → interview_questions.id） | - |
| seq | int | 否 | - | 版本序号 | - |
| source | varchar(20) | 否 | - | 版本来源 | model:模型原始输出、user_edit:用户编辑 |
| content | text(EncryptedText) | 否 | - | 题目内容 JSON：{question, star_points, reference_answer, needs_more_info}（密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_interview_question_versions_question_id | 普通索引 | question_id | 按题目查版本 |

---

### 2.26 interview_edit_history（面试记录编辑历史表）

编辑/删除/恢复/选择版本逐条留痕，restore_state 可整体回放。

| 字段名 | 数据类型 | 允许为空 | 默认值 | 字段含义 | 枚举值说明 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| id | int | 否 | 自增 | 主键ID | - |
| record_id | varchar(64) | 否 | - | 所属面试记录ID（逻辑外键 → interview_records.id） | - |
| question_id | int | 是 | NULL | 关联题目ID（可空；逻辑外键 → interview_questions.id） | - |
| action | varchar(40) | 否 | - | 操作类型 | edit_question:编辑题目、delete_question:删除题目、select_version:选择版本、restore:恢复、edit_advice:编辑建议 |
| summary | text(EncryptedText) | 否 | - | 操作摘要（密文） | - |
| restore_state | text(EncryptedText) | 否 | - | 回放目标状态 JSON（密文） | - |
| created_at | varchar(40) | 否 | 当前 UTC ISO 时间 | 创建时间 | - |

**索引**

| 索引名 | 类型 | 字段 | 说明 |
| :--- | :--- | :--- | :--- |
| PRIMARY | 主键 | id | - |
| ix_interview_edit_history_record_id | 普通索引 | record_id | 按记录查编辑历史 |

---

*共计 26 张数据表*
