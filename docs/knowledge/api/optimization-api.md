# 优化 API 文档

> 协议：HTTP REST
> 基础路径：/api/resume-polish-*、/api/optimization-*、/api/targeted-optimization-*、/api/results、/api/generation-tasks、/api/exports/optimization-report
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

覆盖三类优化：单条经历优化（entry_optimization）、全文润色（full_resume_polish）、岗位定向优化（targeted_optimization），以及结果总览与通用任务删除。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/resume-polish-preview | POST | 全文润色预览 | 实例解锁 |
| 2 | /api/resume-polish-tasks | POST | 创建全文润色任务 | 实例解锁 |
| 3 | /api/optimization-tasks | POST | 创建单条优化任务 | 实例解锁 |
| 4 | /api/optimization-tasks/{task_id} | GET | 查询优化任务 | 实例解锁 |
| 5 | /api/optimization-tasks/{task_id}/events | GET | SSE 进度流 | 实例解锁 |
| 6 | /api/optimization-tasks/{task_id}/start | POST | 启动任务 | 实例解锁 |
| 7 | /api/optimization-tasks/{task_id}/retry | POST | 重试失败任务 | 实例解锁 |
| 8 | /api/optimization-tasks/{task_id}/cancel | POST | 取消任务 | 实例解锁 |
| 9 | /api/optimization-records | GET | 优化记录列表 | 实例解锁 |
| 10 | /api/optimization-records/{record_id} | GET | 优化记录详情 | 实例解锁 |
| 11 | /api/optimization-records/{record_id} | DELETE | 删除优化记录 | 实例解锁 |
| 12 | /api/targeted-optimization-preview | POST | 定向优化预览 | 实例解锁 |
| 13 | /api/targeted-optimization-tasks | POST | 创建定向优化任务 | 实例解锁 |
| 14 | /api/targeted-optimization-tasks/{task_id} | GET | 查询定向优化任务 | 实例解锁 |
| 15 | /api/targeted-optimization-tasks/{task_id}/events | GET | SSE 进度流 | 实例解锁 |
| 16 | /api/targeted-optimization-tasks/{task_id}/start | POST | 启动任务 | 实例解锁 |
| 17 | /api/targeted-optimization-tasks/{task_id}/cancel | POST | 取消任务 | 实例解锁 |
| 18 | /api/targeted-optimization-tasks/{task_id}/retry | POST | 重试失败任务 | 实例解锁 |
| 19 | /api/targeted-optimization-records | GET | 定向优化记录列表 | 实例解锁 |
| 20 | /api/targeted-optimization-records/{record_id} | GET | 定向优化记录详情 | 实例解锁 |
| 21 | /api/results | GET | 结果总览（优化+诊断） | 实例解锁 |
| 22 | /api/generation-tasks/{task_id} | DELETE | 删除任务（通用） | 实例解锁 |
| 23 | /api/exports/optimization-report | POST | 导出完整优化报告 PDF | 实例解锁 |

### 共享请求体

**`EntryOptimizationInput`（单条经历优化）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| resume_id | Integer \| null | 否 | - | 版本 ID；null 用当前选中版本 |
| raw_revision | Integer | 是 | 须等于当前原文版本，否则 409 | 乐观锁 |
| section_type | String | 是 | - | 目标模块类型（如 work_experience） |
| entry_index | Integer | 是 | - | 模块内条目序号（0 起） |
| entry_text | String | 是 | min_length=1, max_length=50000 | 条目原文 |
| additional_request | String | 否 | 默认 `""`，max_length=10000 | 用户补充优化要求 |
| target_position | String \| null | 否 | max_length=200 | 目标岗位职位名（自我评价优化预填）；null 不带目标 |
| job_category | String \| null | 否 | max_length=40 | 岗位类别覆盖；null 取版本默认（再缺省"通用"） |
| strength | String \| null | 否 | max_length=10 | 强度覆盖：轻度/中度/深度；null 取默认中度 |
| allow_identity_info | Boolean | 否 | 默认 false | 是否放行直接身份信息 |
| config_id | Integer | 是 | 需已选中/含密钥/已外发确认 | 模型配置 |

**`FullResumePolishInput`（全文润色创建）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| resume_id | Integer \| null | 否 | - | 版本 ID |
| raw_revision | Integer | 是 | 乐观锁 | 原文版本 |
| allow_identity_info | Boolean | 否 | 默认 false | 身份放行 |
| job_category | String \| null | 否 | max_length=40 | 岗位类别覆盖 |
| strength | String \| null | 否 | max_length=10 | 强度覆盖 |
| config_id | Integer | 是 | 同上 | 模型配置 |

**`FullResumePreviewInput`（全文润色预览）**：`resume_id`、`raw_revision`（必填）、`allow_identity_info`、`config_id`（无 job_category/strength）。

**`TargetedOptimizationInput`（定向优化）** = `MatchingInput` + 覆盖字段：

| 字段名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- |
| resume_id | Integer \| null | 否 | 版本 ID |
| raw_revision | Integer | 是 | 乐观锁 |
| config_id | Integer | 是 | 模型配置 |
| structure_revision | Integer | 否 | 默认 1 |
| allow_identity_info | Boolean | 否 | 默认 false |
| job_target_id | Integer | 是 | 显式选择的岗位目标 ID |
| job_category | String \| null | 否 | 类别覆盖 |
| strength | String \| null | 否 | 强度覆盖 |

`TargetedOptimizationPreviewInput` 同义继承。

### 共享结构

**任务查询响应（optimization / targeted / diagnosis 同族）** 见 [diagnosis-api.md](./diagnosis-api.md)「查询任务」：`{task_id, status, record, error_category, input_snapshot, service, config_revision}`。

**优化记录条目（`GET /api/optimization-records` 列表项）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 记录 ID |
| task_id | String | 来源任务 ID |
| type | String | operation_type：entry_optimization / full_resume_polish |
| created_at | String | 创建时间 |
| raw_revision | Integer | 原文版本 |
| structure_revision | Integer | 结构版本 |
| resume_id | Integer | 版本 ID |
| resume_name | String | 版本名称 |
| input_snapshot | Object | 输入快照 |
| output | String | 模型输出原文 |
| config_revision | Integer | 配置修订号 |

**定向优化记录（`serialize_targeted_record`，列表与详情同构）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 记录 ID |
| task_id | String | 来源任务 ID |
| type | String | 固定 `"targeted_optimization"` |
| created_at | String | 创建时间 |
| resume_id / resume_name | Integer / String | 来源版本 |
| job_target_id | Integer | 绑定岗位目标 |
| raw_revision / structure_revision / config_revision | Integer | 版本快照 |
| input_snapshot | Object | 输入快照 |
| target_snapshot | Object | `{position_name, jd, company}` 目标快照 |
| output | Object | 解析后的输出：`{resume_text, missing_keywords, missing_skills}`（解析失败时全空） |
| suggestion_states | Object | suggestion_id → `{state, decided_at}` |
| suggestions | Array\<Object\> | 派生建议：`{id, section_type, section_title, entry_index, original_text, proposed_text, state, decided_at, conflict}` |
| input_stale | Boolean | 简历输入已变化（读取时标记） |
| target_stale | Boolean | 岗位目标已变化（读取时标记） |

---

## POST /api/resume-polish-preview — 全文润色预览

**入口**：`preview_full_resume_polish`
**鉴权**：需要（实例解锁）
**描述**：展示最终发送文本与服务信息，不创建任务。

### 请求参数

见 `FullResumePreviewInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| final_text | String | 实际外发最终文本（已按身份放行过滤） |
| service | String | 服务 Base URL |
| model | String | 模型名 |
| scope | String | 固定 `"当前结构化简历的全部模块和本次实际发送的未识别内容"` |
| unrecognized_segments | Array\<String\> | 本次包含的未识别片段 |
| allow_identity_info | Boolean | 本次身份放行标志 |
| raw_revision | Integer | 原文版本 |
| config_revision | Integer | 配置修订号 |

---

## POST /api/resume-polish-tasks — 创建全文润色任务

**入口**：`create_full_resume_polish_task`
**鉴权**：需要（实例解锁）
**描述**：创建全文润色任务（task_type=full_resume_polish）。

### 请求参数

见 `FullResumePolishInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| input_snapshot | Object | 固化输入快照 |
| service | String | 服务 Base URL |
| config_revision | Integer | 配置修订号 |
| status | String | 固定 `"created"` |

---

## POST /api/optimization-tasks — 创建单条优化任务

**入口**：`create_optimization_task`
**鉴权**：需要（实例解锁）
**描述**：创建单条经历优化任务（task_type=entry_optimization）。

### 请求参数

见 `EntryOptimizationInput`。

### 响应

同上（`task_id / input_snapshot / service / config_revision / status:"created"`）。

---

## GET /api/optimization-tasks/{task_id} — 查询优化任务

**入口**：`get_optimization_task`
**鉴权**：需要（实例解锁）
**描述**：任务状态与结果。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| status | String | 任务状态 |
| output | String \| null | succeeded 时为优化输出文本，否则 null |
| error_category | String \| null | 失败分类 |
| input_snapshot | Object \| null | 输入快照 |
| service | String \| null | 服务 Base URL |
| config_revision | Integer | 配置修订号 |
| record | Object \| null | 成功落库后的记录摘要（record_json） |

---

## GET /api/optimization-tasks/{task_id}/events — SSE 进度流

**入口**：`stream_optimization_task`
**鉴权**：需要（实例解锁）
**描述**：通用 SSE 模式（见 index）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

SSE 事件流（`event: status` / `event: error`）。

---

## POST /api/optimization-tasks/{task_id}/start — 启动任务

**入口**：`start_optimization_task`
**鉴权**：需要（实例解锁）
**描述**：启动 created 任务。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| status | String | `"running"` 或当前实际状态 |

---

## POST /api/optimization-tasks/{task_id}/retry — 重试任务

**入口**：`retry_optimization_task` → `_retry_failed_task`
**鉴权**：需要（实例解锁）
**描述**：仅 failed 可重试；支持 entry_optimization 与 full_resume_polish。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 失败任务 ID |

### 响应

`{task_id, status:"created", retried_from, input_snapshot, service, config_revision}`（共享重试结构）。

---

## POST /api/optimization-tasks/{task_id}/cancel — 取消任务

**入口**：`cancel_optimization_task`
**鉴权**：需要（实例解锁）
**描述**：取消在途任务。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| status | String | 取消后状态 |

---

## GET /api/optimization-records — 优化记录列表

**入口**：`list_optimization_records`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本的优化记录（不含定向优化）。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | 优化记录条目（见共享结构）；无版本时 `[]` |

---

## GET /api/optimization-records/{record_id} — 优化记录详情

**入口**：`get_optimization_record`
**鉴权**：需要（实例解锁）
**描述**：单条记录，附派生建议与处理状态。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 记录条目 + 详情扩展：`title`（单条经历优化·模块·条目 / 全文润色·全部模块）、`scope`、`suggestion_states`（suggestion_id → {state, decided_at}）、`suggestions`（派生建议数组：`{id, section_type, section_title, entry_index, original_text, proposed_text}`） |

---

## DELETE /api/optimization-records/{record_id} — 删除优化记录

**入口**：`delete_optimization_record`
**鉴权**：需要（实例解锁）
**描述**：删除单条优化记录。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## POST /api/targeted-optimization-preview — 定向优化预览

**入口**：`preview_targeted_optimization`
**鉴权**：需要（实例解锁）
**描述**：定向优化发送前预览（绑定岗位目标）。

### 请求参数

见 `TargetedOptimizationPreviewInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| input_snapshot | Object | 输入快照（含目标范围） |
| service | String | 服务 Base URL |
| config_id | Integer | 配置 ID |
| config_revision | Integer | 配置修订号 |
| raw_revision | Integer | 原文版本 |
| structure_revision | Integer | 结构版本 |
| scope | String | 固定 `"targeted_optimization"` |

---

## POST /api/targeted-optimization-tasks — 创建定向优化任务

**入口**：`create_targeted_optimization_task`
**鉴权**：需要（实例解锁）
**描述**：创建岗位定向优化任务（task_type=targeted_optimization，绑定 job_target_id）。

### 请求参数

见 `TargetedOptimizationInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| input_snapshot | Object | 输入快照 |
| service | String | 服务 Base URL |
| config_revision | Integer | 配置修订号 |
| status | String | 固定 `"created"` |
| job_category | String | 实际生效岗位类别（覆盖值或版本默认） |
| strength | String | 实际生效强度（覆盖值或默认中度） |

---

## GET /api/targeted-optimization-tasks/{task_id} — 查询任务

**入口**：`get_targeted_optimization_task`
**鉴权**：需要（实例解锁）
**描述**：同优化任务查询结构。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status, record, error_category, input_snapshot, service, config_revision}`（同诊断查询结构）。

---

## GET /api/targeted-optimization-tasks/{task_id}/events — SSE 进度流

**入口**：`stream_targeted_optimization_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

SSE 事件流（通用模式）。

---

## POST /api/targeted-optimization-tasks/{task_id}/start — 启动任务

**入口**：`start_targeted_optimization_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status}`（"running" 或当前状态）。

---

## POST /api/targeted-optimization-tasks/{task_id}/cancel — 取消任务

**入口**：`cancel_targeted_optimization_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status}`。

---

## POST /api/targeted-optimization-tasks/{task_id}/retry — 重试任务

**入口**：`retry_targeted_optimization_task` → `_retry_failed_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 失败任务 ID |

### 响应

共享重试结构 `{task_id, status:"created", retried_from, input_snapshot, service, config_revision}`。

---

## GET /api/targeted-optimization-records — 定向优化记录列表

**入口**：`list_targeted_optimization_records`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本的定向优化记录；可按目标筛选。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 默认 | 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Query | job_target_id | Integer | 否 | null | 按岗位目标筛选 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | 定向优化记录（见共享 `serialize_targeted_record`） |
| resume_id | Integer \| null | 当前版本 ID；无版本时 null |
| resume_name | String \| null | 当前版本名称 |

---

## GET /api/targeted-optimization-records/{record_id} — 详情

**入口**：`get_targeted_optimization_record`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | `serialize_targeted_record` 全字段 |

---

## GET /api/results — 结果总览

**入口**：`list_results`
**鉴权**：需要（实例解锁）
**描述**：当前版本的优化（不含定向）与诊断记录合并列表，按创建时间倒序。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | `[{id, task_id, type, title, created_at, raw_revision, structure_revision, scope, resume_id, resume_name}]`；type 为 operation_type 或 `resume_diagnosis` |
| resume_id | Integer \| null | 当前版本 ID |
| resume_name | String \| null | 当前版本名称 |

---

## DELETE /api/generation-tasks/{task_id} — 删除任务（通用）

**入口**：`delete_generation_task`
**鉴权**：需要（实例解锁）
**描述**：删除任意类型生成任务行（结果已删/终态清理场景）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## POST /api/exports/optimization-report — 导出完整优化报告

**入口**：`export_optimization_report`
**鉴权**：需要（实例解锁）
**描述**：一条全文优化记录 → 完整优化报告 PDF；诊断记录可选且须同版本。单条经历优化记录拒绝作为来源。

### 请求参数

**请求体（`OptimizationReportExportPayload`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| record_id | String | 是 | 须存在且 operation_type=full_resume_polish | 全文优化记录 ID |
| diagnosis_record_id | String \| null | 否 | 须属于同一简历版本 | 附带诊断记录 ID |
| format | String | 否 | Literal `"pdf"`，默认 pdf | 导出格式 |

### 响应

二进制 PDF 流，`Content-Disposition: attachment; filename="offresume-optimization-report.pdf"`。

错误：404 记录不存在；409 单条经历优化不可作为报告来源 / 诊断不属于同版本。
