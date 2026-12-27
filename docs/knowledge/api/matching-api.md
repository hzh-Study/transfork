# 岗位匹配 API 文档

> 协议：HTTP REST
> 基础路径：/api/matching-preview、/api/matching-tasks、/api/matching-records
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

岗位匹配：选定简历版本 + 显式岗位目标，调用模型产出匹配分析，成功后落 `matching_records`。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/matching-preview | POST | 匹配发送前预览 | 实例解锁 |
| 2 | /api/matching-tasks | POST | 创建匹配任务 | 实例解锁 |
| 3 | /api/matching-tasks/{task_id} | GET | 查询任务 | 实例解锁 |
| 4 | /api/matching-tasks/{task_id}/events | GET | SSE 进度流 | 实例解锁 |
| 5 | /api/matching-tasks/{task_id}/start | POST | 启动任务 | 实例解锁 |
| 6 | /api/matching-tasks/{task_id}/cancel | POST | 取消任务 | 实例解锁 |
| 7 | /api/matching-tasks/{task_id}/retry | POST | 重试失败任务 | 实例解锁 |
| 8 | /api/matching-records | GET | 匹配记录列表 | 实例解锁 |
| 9 | /api/matching-records/{record_id} | GET | 匹配记录详情 | 实例解锁 |

### 共享请求体（`MatchingInput`；`MatchingPreviewInput` 同义继承）

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| resume_id | Integer \| null | 否 | - | 版本 ID；null 用当前选中版本 |
| raw_revision | Integer | 是 | 须等于当前原文版本，否则 409 | 乐观锁 |
| config_id | Integer | 是 | 需已选中/含密钥/已外发确认 | 模型配置 |
| structure_revision | Integer | 否 | 默认 1 | 结构版本 |
| allow_identity_info | Boolean | 否 | 默认 false | 身份放行 |
| job_target_id | Integer | 是 | 目标须属于该简历版本 | 显式选择的岗位目标 |

### 共享结构：匹配记录（`serialize_matching_record`）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 记录 ID |
| task_id | String | 来源任务 ID |
| type | String | 固定 `"job_matching"` |
| created_at | String | 创建时间 |
| resume_id | Integer \| null | 版本 ID |
| resume_name | String \| null | 版本名称 |
| job_target_id | Integer | 绑定岗位目标 |
| raw_revision / structure_revision / config_revision | Integer | 版本快照 |
| input_snapshot | Object | 发送输入快照 |
| target_snapshot | Object | `{position_name, jd, company}` 目标快照 |
| matching | Object | 模型匹配分析结果 JSON（内容契约由模型输出决定 <!-- TODO: 待确认 -->） |
| input_stale | Boolean | 简历输入已变化（读取时标记） |
| target_stale | Boolean | 目标已变化（读取时标记） |

---

## POST /api/matching-preview — 匹配预览

**入口**：`preview_matching`
**鉴权**：需要（实例解锁）
**描述**：展示将外发的输入快照与服务信息，不创建任务。

### 请求参数

见 `MatchingPreviewInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| input_snapshot | Object | 输入快照 |
| service | String | 服务 Base URL |
| config_id | Integer | 配置 ID |
| config_revision | Integer | 配置修订号 |
| raw_revision | Integer | 原文版本 |
| structure_revision | Integer | 结构版本 |
| scope | String | 固定 `"job_matching"` |

---

## POST /api/matching-tasks — 创建匹配任务

**入口**：`create_matching_task`
**鉴权**：需要（实例解锁）
**描述**：创建匹配任务（task_type=job_matching，绑定 job_target_id）。

### 请求参数

见 `MatchingInput`。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| task_id | String | 任务 ID |
| input_snapshot | Object | 输入快照 |
| service | String | 服务 Base URL |
| config_revision | Integer | 配置修订号 |
| status | String | 固定 `"created"` |

---

## GET /api/matching-tasks/{task_id} — 查询任务

**入口**：`get_matching_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status, record, error_category, input_snapshot, service, config_revision}`（同诊断查询结构；record 成功时为匹配结果）。

---

## GET /api/matching-tasks/{task_id}/events — SSE 进度流

**入口**：`stream_matching_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

SSE 事件流（通用模式）。

---

## POST /api/matching-tasks/{task_id}/start — 启动任务

**入口**：`start_matching_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status}`（"running" 或当前状态）。

---

## POST /api/matching-tasks/{task_id}/cancel — 取消任务

**入口**：`cancel_matching_task`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 任务 ID |

### 响应

`{task_id, status}`。

---

## POST /api/matching-tasks/{task_id}/retry — 重试任务

**入口**：`retry_matching_task` → `_retry_failed_task`
**鉴权**：需要（实例解锁）
**描述**：重试继续绑定原岗位目标。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | task_id | String | 是 | 失败任务 ID |

### 响应

共享重试结构 `{task_id, status:"created", retried_from, input_snapshot, service, config_revision}`。

---

## GET /api/matching-records — 匹配记录列表

**入口**：`list_matching_records`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本的匹配记录，按创建时间倒序。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 默认 | 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Query | job_target_id | Integer | 否 | null | 按岗位目标筛选 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | 匹配记录（见共享结构） |
| resume_id | Integer \| null | 当前版本 ID |
| resume_name | String \| null | 当前版本名称 |

无选中版本时：`{"records": [], "resume_id": null, "resume_name": null}`。

---

## GET /api/matching-records/{record_id} — 匹配记录详情

**入口**：`get_matching_record`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | `serialize_matching_record` 全字段 |
