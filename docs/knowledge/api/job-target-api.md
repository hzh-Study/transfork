# 岗位目标 API 文档

> 协议：HTTP REST
> 基础路径：/api/resume-versions/{version_id}/job-targets、/api/job-targets
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

岗位目标是简历版本的子概念（职位名称 + JD + 可选招聘公司），无全局当前目标；匹配/定向优化每次显式选择一个已保存目标。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/resume-versions/{version_id}/job-targets | GET | 版本下目标列表 | 实例解锁 |
| 2 | /api/resume-versions/{version_id}/job-targets | POST | 新建目标 | 实例解锁 |
| 3 | /api/job-targets/{target_id} | PUT | 更新目标 | 实例解锁 |
| 4 | /api/job-targets/{target_id}/deletion-impact | GET | 删除影响预览 | 实例解锁 |
| 5 | /api/job-targets/{target_id} | DELETE | 删除目标（级联） | 实例解锁 |

### 共享结构：Target（`serialize_job_target`）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 目标 ID |
| resume_id | Integer | 所属简历版本 ID |
| position_name | String | 职位名称（加密；未提供时取 JD 首行前 200 字） |
| jd | String | 岗位描述（加密） |
| company | String \| null | 招聘公司（加密） |
| created_at | String | 创建时间（ISO 8601） |
| updated_at | String | 更新时间（ISO 8601） |

---

## GET /api/resume-versions/{version_id}/job-targets — 目标列表

**入口**：`list_job_targets`
**鉴权**：需要（实例解锁）
**描述**：列出指定简历版本下的全部岗位目标。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 简历版本 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| targets | Array\<Target\> | 目标数组 |

---

## POST /api/resume-versions/{version_id}/job-targets — 新建目标

**入口**：`create_job_target`
**鉴权**：需要（实例解锁）
**描述**：在指定版本下创建岗位目标。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 简历版本 ID |

**请求体（`JobTargetCreateInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| jd | String | 是 | min_length=1, max_length=50000 | 岗位描述 |
| position_name | String \| null | 否 | max_length=200 | 职位名称；缺省取 JD 首行 |
| company | String \| null | 否 | max_length=200 | 招聘公司 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| target | Target | 新建的目标 |

---

## PUT /api/job-targets/{target_id} — 更新目标

**入口**：`update_job_target`
**鉴权**：需要（实例解锁）
**描述**：部分更新目标字段。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | target_id | Integer | 是 | 目标 ID |

**请求体（`JobTargetUpdateInput`）**——全部字段可选，缺省保持原值：

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| position_name | String \| null | 否 | max_length=200 | 职位名称 |
| jd | String \| null | 否 | max_length=50000 | 岗位描述 |
| company | String \| null | 否 | max_length=200 | 招聘公司 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| target | Target | 更新后的目标 |

---

## GET /api/job-targets/{target_id}/deletion-impact — 删除影响预览

**入口**：`job_target_deletion_impact_endpoint` → `job_target_deletion_impact`
**鉴权**：需要（实例解锁）
**描述**：统计绑定该目标的在途任务与各类记录。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | target_id | Integer | 是 | 目标 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| target | Target | 目标本体 |
| tasks | Integer | 绑定的生成任务总数 |
| running_tasks | Integer | 其中在途（created/running）任务数 |
| bound_records | Object | 其余绑定表 → 计数（如 `matching_records`、`optimization_records`、`interview_records`、`job_documents`，键名随 `job_target_bound_tables` 自动发现） |

---

## DELETE /api/job-targets/{target_id} — 删除目标

**入口**：`delete_job_target`
**鉴权**：需要（实例解锁）
**描述**：取消绑定的在途任务并删除目标及其绑定行。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | target_id | Integer | 是 | 目标 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |
| cancelled_running_tasks | Integer | 被取消的在途任务数 |

错误：404 目标不存在。
