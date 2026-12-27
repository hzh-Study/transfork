# 求职文档 API 文档

> 协议：HTTP REST
> 基础路径：/api/job-documents、/api/exports/job-document
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

四类文档：求职信（cover_letter）、投递邮件（application_email）、HR 沟通话术（hr_message）、自我介绍（self_intro）。任务族先例同诊断；成功后落 `job_documents` 记录，正文可编辑并有编辑历史与需核实标记。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/job-documents/preview | POST | 生成前预览 | 实例解锁 |
| 2 | /api/job-documents/tasks | POST | 创建生成任务 | 实例解锁 |
| 3 | /api/job-documents/tasks/{task_id} | GET | 查询任务 | 实例解锁 |
| 4 | /api/job-documents/tasks/{task_id}/events | GET | SSE 进度流 | 实例解锁 |
| 5 | /api/job-documents/tasks/{task_id}/start | POST | 启动任务 | 实例解锁 |
| 6 | /api/job-documents/tasks/{task_id}/cancel | POST | 取消任务 | 实例解锁 |
| 7 | /api/job-documents/tasks/{task_id}/retry | POST | 重试失败任务 | 实例解锁 |
| 8 | /api/job-documents | GET | 文档记录列表 | 实例解锁 |
| 9 | /api/job-documents/{document_id} | GET | 文档详情（含历史） | 实例解锁 |
| 10 | /api/job-documents/{document_id} | PUT | 编辑文档 | 实例解锁 |
| 11 | /api/job-documents/{document_id}/history/{history_id}/restore | POST | 恢复历史版本 | 实例解锁 |
| 12 | /api/job-documents/{document_id}/duplicate | POST | 复制文档 | 实例解锁 |
| 13 | /api/job-documents/{document_id}/markers/{marker_id} | PUT | 更新需核实标记状态 | 实例解锁 |
| 14 | /api/job-documents/{document_id} | DELETE | 删除文档 | 实例解锁 |
| 15 | /api/exports/job-document | POST | 导出文档文件 | 实例解锁 |

### 共享请求体（`JobDocumentInput`，preview 与 tasks 创建共用）

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| doc_type | String | 是 | cover_letter/application_email/hr_message/self_intro | 文档类型 |
| title | String | 是 | min_length=1, max_length=120 | 标题 |
| purpose | String \| null | 否 | max_length=500 | 用途说明 |
| raw_revision | Integer | 是 | 乐观锁 | 原文版本 |
| structure_revision | Integer | 否 | 默认 1 | 结构版本 |
| config_id | Integer | 是 | 需已选中/含密钥/已外发确认 | 模型配置 |
| include_resume | Boolean | 否 | 默认 true | 是否携带简历内容 |
| resume_id | Integer \| null | 否 | - | 引用的版本 ID |
| job_target_id | Integer \| null | 否 | - | 关联岗位目标 |
| career_entry_ids | Array\<Integer\> | 否 | 默认 []，须为已核实条目 | 携带的档案条目 |
| identity_field_ids | Array\<Integer\> | 否 | 默认 [] | 携带的身份字段（生成时固化快照） |
| allow_identity_ids | Array\<Integer\> | 否 | 默认 [] | 本次按次放行的身份字段 |
| tone | String \| null | 否 | max_length=64 | 语气场景字段 |
| salutation | String \| null | 否 | max_length=200 | 称呼（邮件场景） |
| email_subject | String \| null | 否 | max_length=200 | 邮件主题（投递邮件场景） |
| channel | String \| null | 否 | max_length=200 | 渠道上下文（HR 话术场景） |
| intro_duration | String \| null | 否 | `1min` / `3min` | 自我介绍时长 |
| user_context | String \| null | 否 | max_length=4000 | 本次补充上下文 |
| template_id | Integer \| null | 否 | - | 模板 ID（任务创建时钉入内容快照） |

场景字段按 doc_type 校验（未列出的字段只允许 tone/user_context）。

### 共享结构

**文档记录（`serialize_job_document`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 记录 ID |
| task_id | String \| null | 来源任务 ID（复制产生的记录为 null） |
| type | String | 固定 `"job_document"` |
| doc_type | String | 文档类型 |
| doc_type_label | String | 中文类型名（求职信/投递邮件/HR 沟通话术/自我介绍） |
| title | String | 标题 |
| purpose | String \| null | 用途 |
| created_at / updated_at | String | 时间 |
| resume_id | Integer \| null | 来源版本 ID |
| resume_name | String \| null | 来源版本名称 |
| raw_revision / structure_revision | Integer | 创建时版本 |
| target_snapshot | Object \| null | 岗位目标快照 `{position_name, jd, company, ...}` |
| input_stale | Boolean | 简历输入已变化 |
| target_stale | Boolean | 目标已变化 |
| content | String | 当前可编辑正文 |
| markers | Array\<Object\> | 需核实标记（见下） |
| current_history_id | Integer \| null | 当前历史条目 ID |
| input_snapshot | Object | （仅详情/编辑响应 include_snapshot=true 时）输入快照 |
| raw_output | String | （同上）模型原始返回（不可变） |
| operation_params | Object | （同上）任务参数 JSON |

**marker（`job_document_markers`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | `m0`、`m1`… |
| quote | String | 被标记的原文引用 |
| reason | String | 需核实原因 |
| state | String | `pending` / `confirmed` |
| decided_at | String \| null | 处理时间 |

**历史条目（`_job_document_history_payload`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 历史 ID |
| summary | String | 变更摘要 |
| created_at | String | 时间 |
| is_current | Boolean | 是否当前版本 |
| state | Object | `{"content": ..., "title": ..., "purpose": ...}` 快照 |

---

## POST /api/job-documents/preview — 生成预览

**入口**：`preview_job_document`
**鉴权**：需要（实例解锁）
**描述**：展示将外发的输入快照、服务、模板与事实约束，不创建任务。

### 请求参数

见 `JobDocumentInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| input_snapshot | Object | 输入快照 |
| service | Object | `{config_id, name, base_url, model_name, config_revision}` |
| config_id | Integer | 配置 ID |
| config_revision | Integer | 配置修订号 |
| params | Object | 任务参数（场景字段、身份过滤等） |
| template | Object \| null | 模板内容快照（template_content_snapshot） |
| fact_constraints | Array\<String\> | 固定 4 条事实约束文案 |
| raw_revision | Integer \| null | 原文版本 |
| structure_revision | Integer \| null | 结构版本 |
| scope | String | 固定 `"job_document"` |
| identity_filter | Object | 身份过滤结果（released/filtered/fields） |

---

## POST /api/job-documents/tasks — 创建生成任务

**入口**：`create_job_document_task`
**鉴权**：需要（实例解锁）
**描述**：创建任务（task_type=job_document，需外发确认）。

### 请求参数

见 `JobDocumentInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| input_snapshot | Object | 固化输入快照 |
| service | Object | 服务视图（见上） |
| params | Object | 任务参数（含模板快照） |
| template | Object \| null | 模板快照 |
| fact_constraints | Array\<String\> | 事实约束 |
| config_revision | Integer | 配置修订号 |
| status | String | 固定 `"created"` |

---

## GET /api/job-documents/tasks/{task_id} — 查询任务

**入口**：`get_job_document_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| status | String | 任务状态 |
| record | Object \| null | 成功时的文档记录 JSON |
| error_category | String \| null | 失败分类 |
| input_snapshot | Object \| null | 输入快照 |
| params | Object \| null | 任务参数 |
| service | Object \| null | 服务视图 |
| config_revision | Integer | 配置修订号 |

---

## GET /api/job-documents/tasks/{task_id}/events — SSE 进度流

**入口**：`stream_job_document_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

SSE 事件流（通用模式）。

---

## POST /api/job-documents/tasks/{task_id}/start — 启动任务

**入口**：`start_job_document_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status}`。

---

## POST /api/job-documents/tasks/{task_id}/cancel — 取消任务

**入口**：`cancel_job_document_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status}`。

---

## POST /api/job-documents/tasks/{task_id}/retry — 重试任务

**入口**：`retry_job_document_task` → `_retry_failed_task`（require_connectivity=true）
**鉴权**：需要（实例解锁）
**描述**：重试并从固定快照重建预览。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 失败任务 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 新任务 ID |
| status | String | `"created"` |
| retried_from | String | 原任务 ID |
| input_snapshot | Object | 原输入快照 |
| service | String | 服务 Base URL |
| config_revision | Integer | 配置修订号 |
| params | Object | 任务参数 |
| preview | Object | `task_preview_view`（final_text/service/identity/params/template/fact_constraints） |

---

## GET /api/job-documents — 文档列表

**入口**：`list_job_documents`
**鉴权**：需要（实例解锁）
**描述**：文档记录列表（不含快照正文），可按类型/目标筛选。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 默认 | 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Query | doc_type | String | 否 | null | 按文档类型筛选 |
| Query | job_target_id | Integer | 否 | null | 按岗位目标筛选 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | 文档记录（`serialize_job_document`，无 input_snapshot/raw_output/operation_params） |

---

## GET /api/job-documents/{document_id} — 文档详情

**入口**：`get_job_document`
**鉴权**：需要（实例解锁）
**描述**：详情含完整快照与编辑历史。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | document_id | String | 是 | 文档 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 文档记录（include_snapshot=true：含 input_snapshot、raw_output、operation_params） |
| history | Array\<Object\> | 历史条目数组（见共享历史结构） |

---

## PUT /api/job-documents/{document_id} — 编辑文档

**入口**：`update_job_document`
**鉴权**：需要（实例解锁）
**描述**：只改正文/标题/用途，生成一条编辑历史；不回写简历/档案。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | document_id | String | 是 | 文档 ID |

**请求体（`JobDocumentUpdateInput`）**——全部可选，缺省保持原值：

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| content | String \| null | 否 | - | 新正文 |
| title | String \| null | 否 | min_length=1, max_length=120 | 新标题 |
| purpose | String \| null | 否 | max_length=500 | 新用途 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 更新后的文档记录（含快照） |
| history | Array\<Object\> | 更新后的历史列表 |

---

## POST /api/job-documents/{document_id}/history/{history_id}/restore — 恢复历史

**入口**：`restore_job_document_history`
**鉴权**：需要（实例解锁）
**描述**：将指定历史快照恢复为当前内容（新增历史）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | document_id | String | 是 | 文档 ID |
| Path | history_id | Integer | 是 | 历史条目 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 恢复后的文档记录 |
| history | Array\<Object\> | 更新后的历史列表 |

---

## POST /api/job-documents/{document_id}/duplicate — 复制文档

**入口**：`duplicate_job_document`
**鉴权**：需要（实例解锁）
**描述**：复制为新记录（无生成任务、历史重置）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | document_id | String | 是 | 源文档 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 新副本记录（含快照） |

---

## PUT /api/job-documents/{document_id}/markers/{marker_id} — 更新标记状态

**入口**：`update_job_document_marker`
**鉴权**：需要（实例解锁）
**描述**：标记需核实项为 pending/confirmed。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | document_id | String | 是 | 文档 ID |
| Path | marker_id | String | 是 | 标记 ID（m0…） |

**请求体（`MarkerStateInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| state | String | 是 | `pending` / `confirmed` | 新状态 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 更新后的文档记录 |

---

## DELETE /api/job-documents/{document_id} — 删除文档

**入口**：`delete_job_document`
**鉴权**：需要（实例解锁）
**描述**：级联删除快照、原始结果与历史。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | document_id | String | 是 | 文档 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## POST /api/exports/job-document — 导出文档

**入口**：`export_job_document`
**鉴权**：需要（实例解锁）
**描述**：导出单份文档为 txt/md/pdf/docx。

### 请求参数

**请求体（`JobDocumentExportPayload`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| record_id | String | 是 | - | 文档记录 ID |
| format | String | 是 | Literal：`txt` / `md` / `pdf` / `docx` | 导出格式 |

### 响应

二进制文件流，`Content-Disposition: attachment; filename="<标题或文档名>.<format>"`；txt/md 以 UTF-8 文本编码返回，pdf/docx 为二进制。
