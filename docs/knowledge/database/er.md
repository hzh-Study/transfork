# ER 关系图

> 生成时间：2026-12-27
> 说明：按业务模块分区展示，聚焦核心关联字段，省略纯审计字段（created_at / updated_at 等）。DB 层无外键约束，关系均为应用层逻辑外键（代码级联删除/清理）；单一 MySQL 数据源（default / offresume 库）。

---

## 模块一：系统实例与配置

**包含表**：instance_lock、model_configs、custom_templates、identity_fields

**关系说明**：
- 四张表相互独立，无互相引用；`model_configs` 被生成任务与各类记录通过 `config_id` 引用（见跨模块关联）。
- `instance_lock` 是单行表（id 固定 1），保存实例密码与信封加密数据密钥。

```mermaid
erDiagram
    instance_lock {
        int id PK "固定1，非自增"
        varchar(64) password_salt "密码盐"
        text password_hash "密码哈希"
        text data_key_wrapped "KEK封装的数据密钥"
        varchar(16) data_migration_status "migrating迁移中 done完成"
    }
    model_configs {
        int id PK
        text name "配置名称(密文)"
        text base_url "服务地址(密文)"
        text api_key_ciphertext "API Key密文"
        text model_name "模型名(密文)"
        boolean is_selected "是否选中"
        int config_revision "配置修订号"
        boolean api_key_reconfigure_required "恢复后需重配Key"
    }
    custom_templates {
        int id PK
        text name "模板名称(密文)"
        text optimization_rules "优化规则JSON(密文)"
        text keyword_preferences "关键词偏好(密文)"
        text expression_style "表达风格(密文)"
        varchar(16) format_version "格式版本"
        boolean enabled "是否可选"
    }
    identity_fields {
        int id PK
        varchar(32) kind "name姓名 phone电话 email邮箱 address住址 other其他"
        varchar(64) label "other时自定义名"
        text value "字段值(密文)"
    }
```

---

## 模块二：简历版本体系

**包含表**：current_resume、resume_versions、resume_edit_history、resume_source_files、job_targets

**关系说明**：
- `resume_versions` 1:N `resume_edit_history`：每次结构化写入产生一份修改历史快照。
- `resume_versions` 1:1 `resume_source_files`：一份版本至多保留一个导入源文件（resume_id 唯一）。
- `resume_versions` 1:N `job_targets`：一份简历版本可保存多个岗位目标（无全局当前目标）。
- `current_resume` 为 V1 遗留单简历表，仅启动迁移读取，与其余表无关联。

```mermaid
erDiagram
    resume_versions ||--o{ resume_edit_history : "resume_id"
    resume_versions ||--|| resume_source_files : "resume_id"
    resume_versions ||--o{ job_targets : "resume_id"

    current_resume {
        int id PK "V1遗留，迁移后停写"
        text raw_text "原文(密文)"
        varchar(24) parse_status "not_parsed未解析 parsed已解析 parse_failed失败"
        int raw_revision "原文版本"
        int structure_revision "结构版本"
    }
    resume_versions {
        int id PK
        text name "版本名称(密文)"
        varchar(40) job_category "岗位类别:前端开发后端开发产品经理运营设计市场人事行政通用"
        boolean is_selected "是否当前选中"
        text raw_text "原文(密文)"
        varchar(24) parse_status "not_parsed parsed parse_failed"
        int raw_revision "原文版本"
        int structure_revision "结构版本"
        text profile_source_snapshot "档案生成来源快照(密文)"
    }
    resume_edit_history {
        int id PK
        int resume_id FK "关联 resume_versions.id"
        int structure_revision "写入后结构版本"
        text summary "修改摘要(密文)"
        text state_json "结构化状态快照(密文)"
    }
    resume_source_files {
        int id PK
        int resume_id FK UK "关联 resume_versions.id，一版本一文件"
        text filename "文件名(密文)"
        int size "字节数"
        lonblob content "文件内容(加密)"
    }
    job_targets {
        int id PK
        int resume_id FK "关联 resume_versions.id"
        text position_name "职位名称(密文)"
        text jd "职位描述(密文)"
        text company "招聘公司(密文)"
    }
```

---

## 模块三：生成任务与分析记录

**包含表**：generation_tasks、diagnosis_records、matching_records、optimization_records

**关系说明**：
- `generation_tasks` 1:N `diagnosis_records` / `matching_records` / `optimization_records`：每条成功记录回指来源任务（task_id）。
- `generation_tasks` N:1 `job_targets`：匹配与岗位定向优化任务通过 job_target_id 绑定岗位目标（动态级联发现）。
- `matching_records`、`optimization_records` 同样携带 job_target_id 绑定列；记录同时引用 `resume_versions` 与 `model_configs.config_id`。

```mermaid
erDiagram
    model_configs ||--o{ generation_tasks : "config_id"
    resume_versions ||--o{ generation_tasks : "resume_id"
    job_targets ||--o{ generation_tasks : "job_target_id"
    generation_tasks ||--o{ diagnosis_records : "task_id"
    generation_tasks ||--o{ matching_records : "task_id"
    generation_tasks ||--o{ optimization_records : "task_id"
    job_targets ||--o{ matching_records : "job_target_id"
    job_targets ||--o{ optimization_records : "job_target_id"

    generation_tasks {
        varchar(64) id PK
        varchar(64) task_type "entry_optimization条目优化 full_resume_polish全文润色 resume_diagnosis诊断 job_matching匹配 targeted_optimization定向优化 job_document文档 interview_preparation面试"
        int resume_id FK "关联 resume_versions.id"
        varchar(32) status "created running succeeded failed cancelled timeout result_deleted"
        int config_id FK "关联 model_configs.id"
        int config_revision "发起时配置修订号"
        text input_snapshot "输入快照(密文)"
        text operation_params "任务参数(密文)"
        varchar(128) error_category "失败原因分类"
        varchar(40) terminal_at "终态时间(保留期起算)"
        int job_target_id FK "关联 job_targets.id"
    }
    diagnosis_records {
        varchar(64) id PK
        varchar(64) task_id FK "关联 generation_tasks.id"
        int resume_id FK "关联 resume_versions.id"
        text diagnosis_json "诊断结果(密文)"
        int config_revision "配置修订号"
    }
    matching_records {
        varchar(64) id PK
        varchar(64) task_id FK "关联 generation_tasks.id"
        int resume_id FK "关联 resume_versions.id"
        int job_target_id FK "关联 job_targets.id"
        text target_snapshot "岗位目标快照(密文)"
        text matching_json "匹配结果(密文)"
    }
    optimization_records {
        varchar(64) id PK
        varchar(64) task_id FK "关联 generation_tasks.id"
        int resume_id FK "关联 resume_versions.id"
        varchar(64) operation_type "entry_optimization full_resume_polish targeted_optimization"
        text output_text "优化输出(密文)"
        text suggestion_states "建议处理状态JSON(密文)"
        int job_target_id FK "定向优化绑定目标"
        text target_snapshot "目标快照(密文)"
    }
```

---

## 模块四：检测记录

**包含表**：ats_records、risk_records

**关系说明**：
- `ats_records` N:1 `resume_versions`、`risk_records` N:1 `resume_versions`：每条检测记录归属一份简历版本，携带创建时 raw/structure 版本用于旧内容标记。
- 两表相互独立，无直接关联。

```mermaid
erDiagram
    resume_versions ||--o{ ats_records : "resume_id"
    resume_versions ||--o{ risk_records : "resume_id"

    ats_records {
        varchar(64) id PK
        int resume_id FK "关联 resume_versions.id"
        int raw_revision "检测时原文版本"
        int structure_revision "检测时结构版本"
        text input_snapshot "检测输入快照(密文)"
        text analysis_json "四维评分与整改建议(密文)"
        varchar(20) source_kind "text_only仅文本 retained保留源文件 temp临时文件"
        varchar(200) source_fingerprint "来源文件指纹"
        text remediation_states "整改处理状态JSON(密文)"
    }
    risk_records {
        varchar(64) id PK
        int resume_id FK "关联 resume_versions.id"
        int raw_revision "检测时原文版本"
        int structure_revision "检测时结构版本"
        text input_snapshot "检测输入快照(密文)"
        varchar(40) rule_version "规则版本"
        text results_json "六类规则结果(密文)"
        text finding_states "用户处理状态JSON(密文)"
    }
```

---

## 模块五：职业档案

**包含表**：career_entries、career_entry_history、career_entry_sources、career_entry_references、career_extract_candidates

**关系说明**：
- `career_entries` 1:N `career_entry_history`：每次实际写入保存完整状态快照。
- `career_entries` 1:N `career_entry_sources`：条目可有来源简历记录（来源删除后保留快照并标记 deleted）。
- `career_entries` 1:N `career_entry_references`：简历版本/生成记录引用条目的方向记录（ref_kind/ref_id 多态）。
- `career_extract_candidates` N:1 `resume_versions`：提取候选来自某份简历，确认后落为 `career_entries`（应用层转换，无行级外键）。

```mermaid
erDiagram
    career_entries ||--o{ career_entry_history : "entry_id"
    career_entries ||--o{ career_entry_sources : "entry_id"
    career_entries ||--o{ career_entry_references : "entry_id"
    resume_versions ||--o{ career_entry_sources : "resume_id"
    resume_versions ||--o{ career_extract_candidates : "resume_id"

    career_entries {
        int id PK
        varchar(40) entry_type "work_experience project_experience skill certificate award education"
        varchar(20) status "draft草稿 pending待确认 verified已核实"
        int revision "并发编辑版本号"
        text title "标题(密文)"
        text body "正文(密文)"
        text org "组织(密文)"
        text tags "标签JSON(密文)"
    }
    career_entry_history {
        int id PK
        int entry_id FK "关联 career_entries.id"
        text summary "修改摘要(密文)"
        text state_json "条目状态快照(密文)"
    }
    career_entry_sources {
        int id PK
        int entry_id FK "关联 career_entries.id"
        int resume_id FK "关联 resume_versions.id"
        text source_name "来源名称快照(密文)"
        varchar(20) source_status "active有效 deleted来源已删"
    }
    career_entry_references {
        int id PK
        int entry_id FK "关联 career_entries.id"
        varchar(30) ref_kind "resume简历 generation_record生成记录"
        varchar(64) ref_id "引用方ID"
        varchar(30) ref_status "active source_modified条目已改 source_deleted条目已删"
    }
    career_extract_candidates {
        int id PK
        int resume_id FK "关联 resume_versions.id"
        varchar(20) origin "structured结构化 unrecognized未识别"
        varchar(40) entry_type "六种档案类型或NULL"
        varchar(20) state "active未确认 confirmed已确认 discarded已放弃"
        text body "候选正文(密文)"
        text source_text "来源片段快照(密文)"
    }
```

---

## 模块六：求职文档

**包含表**：job_documents、job_document_history

**关系说明**：
- `job_documents` 1:N `job_document_history`：每次内容/标题写入保存完整状态快照；`current_history_id` 指向当前选定历史版本。
- `job_documents` N:1 `generation_tasks`（task_id 可空，复制件无任务）、N:1 `resume_versions`（通用文档可空）。

```mermaid
erDiagram
    generation_tasks ||--o{ job_documents : "task_id"
    resume_versions ||--o{ job_documents : "resume_id"
    job_documents ||--o{ job_document_history : "document_id"

    job_documents {
        varchar(64) id PK
        varchar(64) task_id FK "关联 generation_tasks.id，可空"
        int resume_id FK "关联 resume_versions.id，可空"
        varchar(40) doc_type "cover_letter求职信 application_email申请邮件 hr_message HR话术 self_intro自我介绍"
        text title "标题(密文)"
        text input_snapshot "输入快照(密文)"
        text raw_output "模型原始结果，不可变(密文)"
        text content "可编辑正文(密文)"
        text operation_params "生成参数(密文)"
        text target_snapshot "岗位目标快照(密文)"
        text verify_states "需核实标记状态JSON(密文)"
        int current_history_id "当前选定历史版本"
    }
    job_document_history {
        int id PK
        varchar(64) document_id FK "关联 job_documents.id"
        text summary "修改摘要(密文)"
        text state_json "content/title/purpose快照(密文)"
    }
```

---

## 模块七：面试准备

**包含表**：interview_records、interview_questions、interview_question_versions、interview_edit_history

**关系说明**：
- `interview_records` 1:N `interview_questions`：一份面试准备记录包含多道题目槽位（软删除）。
- `interview_questions` 1:N `interview_question_versions`：每道题的全部版本（model / user_edit）挂在槽位下；`current_version_id` 指向当前选定版本。
- `interview_records` 1:N `interview_edit_history`：编辑/删除/恢复/选版本逐条留痕。
- 记录通过 task_id 回指 `generation_tasks`，通过 resume_id 引用 `resume_versions`。

```mermaid
erDiagram
    generation_tasks ||--o{ interview_records : "task_id"
    resume_versions ||--o{ interview_records : "resume_id"
    interview_records ||--o{ interview_questions : "record_id"
    interview_questions ||--o{ interview_question_versions : "question_id"
    interview_records ||--o{ interview_edit_history : "record_id"

    interview_records {
        varchar(64) id PK
        varchar(64) task_id FK "关联 generation_tasks.id"
        int resume_id FK "关联 resume_versions.id"
        text input_snapshot "输入快照(密文)"
        text target_snapshot "岗位目标快照，可空(密文)"
        text advice_original "模型原始建议，不可变(密文)"
        text advice_current "当前建议正文(密文)"
        varchar(20) status "generating生成中 organizing待整理 ready已准备"
        int config_id FK "关联 model_configs.id"
    }
    interview_questions {
        int id PK
        varchar(64) record_id FK "关联 interview_records.id"
        varchar(40) category "resume_followup简历追问 behavioral行为 professional专业 general通用"
        int order_index "排序"
        boolean deleted "软删除标记"
        int current_version_id "当前选定版本"
    }
    interview_question_versions {
        int id PK
        int question_id FK "关联 interview_questions.id"
        int seq "版本序号"
        varchar(20) source "model模型输出 user_edit用户编辑"
        text content "题目JSON(密文)"
    }
    interview_edit_history {
        int id PK
        varchar(64) record_id FK "关联 interview_records.id"
        int question_id FK "关联 interview_questions.id，可空"
        varchar(40) action "edit_question delete_question select_version restore edit_advice"
        text summary "操作摘要(密文)"
        text restore_state "回放目标状态(密文)"
    }
```

---

## 跨模块关联

**说明**：列出跨越以上模块边界的关联关系，帮助理解整体数据流向。全部为应用层逻辑外键（DB 无 FK 约束）。

| 主表 | 关联表 | 关联字段 | 关系 | 跨模块含义 |
| :--- | :--- | :--- | :--- | :--- |
| generation_tasks | model_configs | generation_tasks.config_id → model_configs.id | N:1 | 任务使用哪份模型配置（任务 → 配置） |
| generation_tasks | resume_versions | generation_tasks.resume_id → resume_versions.id | N:1 | 任务关联的简历版本（任务 → 简历） |
| generation_tasks | job_targets | generation_tasks.job_target_id → job_targets.id | N:1 | 匹配/定向优化绑定岗位目标（任务 → 简历） |
| diagnosis_records | generation_tasks | diagnosis_records.task_id → generation_tasks.id | N:1 | 诊断记录来源任务（分析记录 → 任务） |
| matching_records | generation_tasks | matching_records.task_id → generation_tasks.id | N:1 | 匹配记录来源任务（分析记录 → 任务） |
| optimization_records | generation_tasks | optimization_records.task_id → generation_tasks.id | N:1 | 优化记录来源任务（分析记录 → 任务） |
| matching_records | job_targets | matching_records.job_target_id → job_targets.id | N:1 | 匹配记录绑定岗位目标（分析记录 → 简历） |
| optimization_records | job_targets | optimization_records.job_target_id → job_targets.id | N:1 | 定向优化绑定岗位目标（分析记录 → 简历） |
| ats_records | resume_versions | ats_records.resume_id → resume_versions.id | N:1 | ATS 检测归属简历版本（检测 → 简历） |
| risk_records | resume_versions | risk_records.resume_id → resume_versions.id | N:1 | 风险检测归属简历版本（检测 → 简历） |
| career_entry_sources | resume_versions | career_entry_sources.resume_id → resume_versions.id | N:1 | 档案条目来源简历（档案 → 简历） |
| career_extract_candidates | resume_versions | career_extract_candidates.resume_id → resume_versions.id | N:1 | 提取候选来源简历（档案 → 简历） |
| career_entry_references | resume_versions / 生成记录 | career_entry_references.ref_kind + ref_id（多态） | N:1 | 条目被简历/生成记录引用（档案 → 简历/生成） |
| job_documents | generation_tasks | job_documents.task_id → generation_tasks.id | N:1 | 文档来源生成任务（求职文档 → 任务） |
| job_documents | resume_versions | job_documents.resume_id → resume_versions.id | N:1 | 文档归属简历版本（求职文档 → 简历） |
| interview_records | generation_tasks | interview_records.task_id → generation_tasks.id | N:1 | 面试记录来源任务（面试 → 任务） |
| interview_records | resume_versions | interview_records.resume_id → resume_versions.id | N:1 | 面试记录归属简历版本（面试 → 简历） |
| interview_records | model_configs | interview_records.config_id → model_configs.id | N:1 | 面试生成使用模型配置（面试 → 配置） |
| diagnosis_records | model_configs | diagnosis_records.config_revision（随记录固化） | N:1 | 诊断时配置修订快照（分析记录 → 配置） |
