# 简历诊断 API 文档

> 协议：HTTP REST
> 基础路径：/api/diagnosis-preview、/api/diagnosis-tasks、/api/diagnosis-records
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

全文诊断：调用模型对当前结构化简历全文分析，成功后落 `diagnosis_records`。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/diagnosis-preview | POST | 诊断发送前预览 | 实例解锁 |
| 2 | /api/diagnosis-tasks | POST | 创建诊断任务 | 实例解锁 |
| 3 | /api/diagnosis-tasks/{task_id} | GET | 查询任务状态 | 实例解锁 |
| 4 | /api/diagnosis-tasks/{task_id}/events | GET | SSE 进度流 | 实例解锁 |
| 5 | /api/diagnosis-tasks/{task_id}/start | POST | 启动任务 | 实例解锁 |
| 6 | /api/diagnosis-tasks/{task_id}/cancel | POST | 取消任务 | 实例解锁 |
| 7 | /api/diagnosis-tasks/{task_id}/retry | POST | 重试失败任务 | 实例解锁 |
| 8 | /api/diagnosis-records | GET | 诊断记录列表 | 实例解锁 |
| 9 | /api/diagnosis-records/{record_id} | GET | 诊断记录详情 | 实例解锁 |
| 10 | /api/diagnosis-records/{record_id} | DELETE | 删除诊断记录 | 实例解锁 |

### 共享请求体（`DiagnosisInput`；`DiagnosisPreviewInput` 同义继承）

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| resume_id | Integer \| null | 否 | - | 简历版本 ID；null 用当前选中版本 |
| raw_revision | Integer | 是 | 须等于版本当前原文版本，否则 409 | 乐观锁 |
| config_id | Integer | 是 | 配置须存在、已选中、含密钥且已外发确认 | 使用的模型配置 |
| structure_revision | Integer | 否 | 默认 1 | 结构版本 |
| allow_identity_info | Boolean | 否 | 默认 false | 是否放行直接身份信息（否则外发前脱敏） |

### 共享结构：诊断记录条目（列表/详情通用）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 记录 ID（uuid hex） |
| task_id | String | 来源任务 ID |
| type | String | 固定 `"resume_diagnosis"` |
| title | String | 固定 `"全文诊断 · 全部模块"` |
| created_at | String | 创建时间（ISO 8601） |
| raw_revision | Integer | 创建时原文版本 |
| structure_revision | Integer | 创建时结构版本 |
| scope | String | 固定 `"当前结构化简历全文"` |
| resume_id | Integer | 版本 ID（列表接口含；详情接口无 resume_id/resume_name） |
| resume_name | String | 版本名称（列表接口含） |
| input_snapshot | Object | 发送输入快照（full_resume 快照：sections、unrecognized_segments、identity_filter 等） |
| diagnosis | Object | 模型诊断结果 JSON（内容契约由模型输出决定 <!-- TODO: 待确认 -->） |
| config_revision | Integer | 创建时配置修订号 |

---

## POST /api/diagnosis-preview — 诊断预览

**入口**：`preview_diagnosis`
**鉴权**：需要（实例解锁）
**描述**：展示将要发送的输入快照与服务信息，不创建任务。

### 请求参数

见共享 `DiagnosisPreviewInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| input_snapshot | Object | 将外发的输入快照 |
| service | String | 模型服务 Base URL |
| config_id | Integer | 配置 ID |
| config_revision | Integer | 配置修订号 |
| raw_revision | Integer | 原文版本 |
| structure_revision | Integer | 结构版本 |

---

## POST /api/diagnosis-tasks — 创建诊断任务

**入口**：`create_diagnosis_task`
**鉴权**：需要（实例解锁）
**描述**：创建任务（status=created），需再调 start 启动。

### 请求参数

见共享 `DiagnosisInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| input_snapshot | Object | 固化的输入快照 |
| service | String | 模型服务 Base URL |
| config_revision | Integer | 配置修订号 |
| status | String | 固定 `"created"` |

---

## GET /api/diagnosis-tasks/{task_id} — 查询任务

**入口**：`get_diagnosis_task`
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
| status | String | created/running/succeeded/failed/cancelled/timeout |
| record | Object \| null | 成功时为诊断记录 JSON（同诊断记录条目结构的 diagnosis 等）；未成功 null |
| error_category | String \| null | 失败分类 |
| input_snapshot | Object \| null | 输入快照 |
| service | String \| null | 服务 Base URL |
| config_revision | Integer | 配置修订号 |

---

## GET /api/diagnosis-tasks/{task_id}/events — SSE 进度流

**入口**：`stream_diagnosis_task`
**鉴权**：需要（实例解锁）
**描述**：`text/event-stream` 轮询任务状态（通用模式见 index）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

SSE 事件流：`event: status`，`data: {"task_id","status","output","error_category"}`；任务不存在 `event: error`；超时兜底事件。

---

## POST /api/diagnosis-tasks/{task_id}/start — 启动任务

**入口**：`start_diagnosis_task`
**鉴权**：需要（实例解锁）
**描述**：将 created 任务置为 running 并执行。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| status | String | `"running"`（或返回当前实际状态） |

---

## POST /api/diagnosis-tasks/{task_id}/cancel — 取消任务

**入口**：`cancel_diagnosis_task`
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
| status | String | 取消后的状态（cancelled） |

---

## POST /api/diagnosis-tasks/{task_id}/retry — 重试任务

**入口**：`retry_diagnosis_task` → `_retry_failed_task`
**鉴权**：需要（实例解锁）
**描述**：仅 failed 任务可重试；以原输入快照创建新任务（需已选配置、含密钥、已外发确认）。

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

错误：404 找不到诊断任务；409 非失败任务 / 未选配置 / 缺密钥 / 未确认外发。

---

## GET /api/diagnosis-records — 记录列表

**入口**：`list_diagnosis_records`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本的全部诊断记录（含完整快照与结果）。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | 诊断记录条目数组（结构见共享「诊断记录条目」）；无版本时 `[]` |

---

## GET /api/diagnosis-records/{record_id} — 记录详情

**入口**：`get_diagnosis_record`
**鉴权**：需要（实例解锁）
**描述**：单条诊断记录。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 诊断记录条目（详情版无 resume_id/resume_name/scope 之外的列表扩展字段，含 id、task_id、type、title、created_at、raw/structure_revision、scope、input_snapshot、diagnosis、config_revision） |

---

## DELETE /api/diagnosis-records/{record_id} — 删除记录

**入口**：`delete_diagnosis_record`
**鉴权**：需要（实例解锁）
**描述**：删除单条诊断记录。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |
