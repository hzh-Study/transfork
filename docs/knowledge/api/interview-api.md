# 面试准备 API 文档

> 协议：HTTP REST
> 基础路径：/api/interview-preview、/api/interview-tasks、/api/interview-records、/api/exports/interview-handbook
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

面试准备任务：选定简历版本 + 可选岗位目标 + 已核实档案条目，生成面试问题与建议；成功后落 `interview_records`，题目多版本管理、记录编辑历史与手册导出。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/interview-preview | POST | 生成前预览 | 实例解锁 |
| 2 | /api/interview-tasks | POST | 创建面试准备任务 | 实例解锁 |
| 3 | /api/interview-tasks/{task_id} | GET | 查询任务 | 实例解锁 |
| 4 | /api/interview-tasks/{task_id}/events | GET | SSE 进度流 | 实例解锁 |
| 5 | /api/interview-tasks/{task_id}/start | POST | 启动任务 | 实例解锁 |
| 6 | /api/interview-tasks/{task_id}/cancel | POST | 取消任务 | 实例解锁 |
| 7 | /api/interview-tasks/{task_id}/retry | POST | 重试失败任务 | 实例解锁 |
| 8 | /api/interview-records | GET | 记录列表 | 实例解锁 |
| 9 | /api/interview-records/{record_id} | GET | 记录详情（含题目） | 实例解锁 |
| 10 | /api/interview-records/{record_id} | PATCH | 变更记录状态 | 实例解锁 |
| 11 | /api/interview-records/{record_id}/advice | POST | 编辑面试建议 | 实例解锁 |
| 12 | /api/interview-records/{record_id} | DELETE | 删除记录 | 实例解锁 |
| 13 | /api/interview-records/{record_id}/questions/{question_id}/regenerate | POST | 重新生成单题 | 实例解锁 |
| 14 | /api/interview-records/{record_id}/questions/{question_id}/edit | POST | 编辑单题 | 实例解锁 |
| 15 | /api/interview-records/{record_id}/questions/{question_id}/delete | POST | 删除单题 | 实例解锁 |
| 16 | /api/interview-records/{record_id}/questions/{question_id}/versions/{version_id}/select | POST | 切换单题当前版本 | 实例解锁 |
| 17 | /api/interview-records/{record_id}/history | GET | 记录编辑历史 | 实例解锁 |
| 18 | /api/interview-records/{record_id}/history/{history_id}/restore | POST | 恢复历史 | 实例解锁 |
| 19 | /api/exports/interview-handbook | POST | 导出手册 | 实例解锁 |

### 共享请求体（`InterviewInput`；`InterviewPreviewInput` 同义继承）

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| resume_id | Integer \| null | 否 | - | 版本 ID；null 用当前选中版本 |
| raw_revision | Integer | 是 | 乐观锁，否则 409 | 原文版本 |
| structure_revision | Integer | 否 | 默认 1 | 结构版本 |
| config_id | Integer | 是 | 需已选中/含密钥/已外发确认 | 模型配置 |
| job_target_id | Integer \| null | 否 | - | 可选岗位目标 |
| career_entry_ids | Array\<Integer\> | 否 | 默认 []，须为已核实条目 | 携带档案条目 |
| include_unrecognized | Boolean | 否 | 默认 false | 是否包含未识别内容 |
| allowed_identity_ids | Array\<Integer\> | 否 | 默认 [] | 按次放行身份字段 |
| categories | Array\<String\> | 是 | min_length=1；∈ {resume_followup, behavioral, professional, general} | 问题类别 |
| question_count | Integer | 是 | ge=1, le=50 | 问题数量上限 |
| supplementary_context | String | 否 | 默认 `""`，max_length=5000 | 用户补充上下文 |
| template_id | Integer \| null | 否 | - | 模板 ID（创建时钉入快照） |

### 共享结构

**面试记录（`serialize_interview_record`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 记录 ID |
| task_id | String | 来源任务 ID |
| type | String | 固定 `"interview_preparation"` |
| created_at | String | 创建时间 |
| resume_id / resume_name | Integer / String \| null | 来源版本 |
| raw_revision / structure_revision / config_revision | Integer | 版本快照 |
| status | String | `generating` / `organizing` / `ready` |
| status_label | String | 生成中 / 待整理 / 已准备 |
| input_snapshot | Object | 输入快照 |
| target_snapshot | Object \| null | 目标快照 `{position_name, jd, company}` |
| generation_params | Object | 生成参数 |
| advice_original | String | 模型原始建议 |
| advice_current | String | 当前（可编辑）建议 |
| input_stale | Boolean | 简历输入已变化 |
| target_stale | Boolean | 目标已变化 |
| questions | Array\<Object\> | （仅详情接口）题目数组，见下 |

**题目（`serialize_interview_question` / `interview_questions_of` 项）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 题目槽位 ID |
| category | String | 类别 |
| category_label | String | 中文类别名 |
| order_index | Integer | 排序序号 |
| deleted | Boolean | 是否已删除（软删） |
| current_version | Object \| null | 当前版本（见「版本」） |
| versions | Array\<Object\> | 全部版本 |

**版本（`serialize_interview_version`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 版本 ID |
| seq | Integer | 版本序号 |
| source | String | 来源（如生成/编辑 <!-- TODO: 待确认 -->） |
| content | Object | 题目内容（content JSON 解析：`{question, star_points, reference_answer, ...}` <!-- TODO: 待确认 -->） |
| is_current | Boolean | 是否当前选定版本 |
| created_at | String | 创建时间 |

---

## POST /api/interview-preview — 生成预览

**入口**：`preview_interview`
**鉴权**：需要（实例解锁）
**描述**：展示最终发送文本、身份、服务、参数与事实约束，不创建任务。

### 请求参数

见 `InterviewPreviewInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| input_snapshot | Object | 输入快照 |
| final_text | String | 实际外发最终文本 |
| identity | Object | 身份放行结果（released/filtered/fields） |
| service | Object | `{config_id, name, base_url, model_name, config_revision}` |
| params | Object | 生成参数 |
| template | Object \| null | 模板内容快照 |
| fact_constraints | Array\<String\> | 固定事实约束 4 条 |
| raw_revision | Integer | 原文版本 |
| structure_revision | Integer | 结构版本 |

---

## POST /api/interview-tasks — 创建任务

**入口**：`create_interview_task`
**鉴权**：需要（实例解锁）
**描述**：创建面试准备任务（task_type=interview_preparation，需外发确认）。

### 请求参数

见 `InterviewInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| input_snapshot | Object | 固化输入快照 |
| final_text | String | 外发最终文本 |
| identity | Object | 身份放行结果 |
| service | Object | 服务视图 |
| params | Object | 生成参数 |
| template | Object \| null | 模板快照 |
| fact_constraints | Array\<String\> | 事实约束 |
| config_revision | Integer | 配置修订号 |
| status | String | 固定 `"created"` |

---

## GET /api/interview-tasks/{task_id} — 查询任务

**入口**：`get_interview_task`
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
| record | Object \| null | 成功时的记录 JSON |
| error_category | String \| null | 失败分类 |
| input_snapshot | Object \| null | 输入快照 |
| params | Object \| null | 生成参数 |
| service | Object \| null | 服务视图 |
| config_revision | Integer | 配置修订号 |

---

## GET /api/interview-tasks/{task_id}/events — SSE 进度流

**入口**：`stream_interview_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

SSE 事件流（通用模式）。

---

## POST /api/interview-tasks/{task_id}/start — 启动任务

**入口**：`start_interview_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status}`（"running" 或当前状态）。

---

## POST /api/interview-tasks/{task_id}/cancel — 取消任务

**入口**：`cancel_interview_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status}`。

---

## POST /api/interview-tasks/{task_id}/retry — 重试任务

**入口**：`retry_interview_task` → `_retry_failed_task`（require_connectivity=true）+ 重建预览
**鉴权**：需要（实例解锁）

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
| params | Object | 生成参数 |
| preview | Object | `task_preview_view`（final_text/service/identity/params/template/fact_constraints） |

---

## GET /api/interview-records — 记录列表

**入口**：`list_interview_records`
**鉴权**：需要（实例解锁）
**描述**：按简历版本筛选的记录列表（不含题目）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 默认 | 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Query | resume_id | Integer | 否 | null | 按版本筛选 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | 面试记录（`serialize_interview_record`，无 questions） |
| resume_id | Integer \| null | 筛选版本 ID |
| resume_name | String \| null | 筛选版本名称 |

---

## GET /api/interview-records/{record_id} — 记录详情

**入口**：`get_interview_record`
**鉴权**：需要（实例解锁）
**描述**：详情含全部题目（含软删与版本）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 面试记录全字段 + `questions`（题目数组，见共享结构） |

---

## PATCH /api/interview-records/{record_id} — 变更记录状态

**入口**：`update_interview_record_status`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

**请求体（`InterviewRecordStatusInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| status | String | 是 | max_length=20，须 ∈ {generating, organizing, ready} | 目标状态 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 更新后的面试记录 |

---

## POST /api/interview-records/{record_id}/advice — 编辑建议

**入口**：`edit_interview_advice`
**鉴权**：需要（实例解锁）
**描述**：编辑当前建议（advice_current），原始建议（advice_original）保留。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

**请求体（`InterviewAdviceInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| advice | String | 是 | max_length=20000 | 新建议文本 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| advice_original | String | 原始建议（不变） |
| advice_current | String | 编辑后的当前建议 |

---

## DELETE /api/interview-records/{record_id} — 删除记录

**入口**：`delete_interview_record`
**鉴权**：需要（实例解锁）
**描述**：级联删除题目版本、历史与引用行。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## POST .../questions/{question_id}/regenerate — 重新生成单题

**入口**：`regenerate_interview_question`
**鉴权**：需要（实例解锁）
**描述**：为单个题目创建再生成任务（新版本待任务成功后产生）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |
| Path | question_id | Integer | 是 | 题目 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 新任务 ID |
| status | String | 固定 `"created"` |
| question_id | Integer | 目标题目 ID |
| input_snapshot | Object | 输入快照 |
| final_text | String \| null | 外发文本 |
| service | String | 服务 Base URL |
| config_revision | Integer | 配置修订号 |

---

## POST .../questions/{question_id}/edit — 编辑单题

**入口**：`edit_interview_question`
**鉴权**：需要（实例解锁）
**描述**：部分编辑生成新版本并设为当前（未提交字段沿用当前版本）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |
| Path | question_id | Integer | 是 | 题目 ID |

**请求体（`InterviewQuestionEditInput`）**——全部可选：

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| question | String \| null | 否 | max_length=2000 | 题干 |
| star_points | Array\<String\> \| null | 否 | max_length=50 | STAR 要点 |
| reference_answer | String \| null | 否 | max_length=20000 | 参考答案 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| question | Object | 题目（含新版本；见共享结构） |

---

## POST .../questions/{question_id}/delete — 删除单题

**入口**：`delete_interview_question`
**鉴权**：需要（实例解锁）
**描述**：软删题目（deleted=true，历史版本保留）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |
| Path | question_id | Integer | 是 | 题目 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| question | Object | 题目（deleted=true） |

---

## POST .../questions/{question_id}/versions/{version_id}/select — 切换单题版本

**入口**：`select_interview_question_version`
**鉴权**：需要（实例解锁）
**描述**：把指定版本设为该题当前版本。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |
| Path | question_id | Integer | 是 | 题目 ID |
| Path | version_id | Integer | 是 | 版本 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| question | Object | 题目（current_version 已切换） |

---

## GET /api/interview-records/{record_id}/history — 记录编辑历史

**入口**：`list_interview_record_history`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| history | Array\<Object\> | `[{id, question_id, action, summary, created_at}]` |

---

## POST /api/interview-records/{record_id}/history/{history_id}/restore — 恢复历史

**入口**：`restore_interview_record_history`
**鉴权**：需要（实例解锁）
**描述**：恢复指定历史状态。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |
| Path | history_id | Integer | 是 | 历史 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| restored | Boolean | 固定 true |

---

## POST /api/exports/interview-handbook — 导出面试手册

**入口**：`export_interview_handbook`
**鉴权**：需要（实例解锁）
**描述**：导出选定（未删除）题目的当前版本为 txt/md/pdf/docx；删除/未选中题目与输入快照不进入文件。

### 请求参数

**请求体（`InterviewHandbookExportPayload`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| record_id | String | 是 | 须存在（404） | 记录 ID |
| format | String | 是 | Literal：`txt` / `md` / `pdf` / `docx` | 导出格式 |
| question_ids | Array\<Integer\> \| null | 否 | null=全部未删除题目 | 选定题目 ID |
| include_source_meta | Boolean | 否 | 默认 true | 是否包含来源管理字段 |

### 响应

二进制/文本文件流，`Content-Disposition: attachment; filename="<文件名>.<format>"`。
