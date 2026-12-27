# 风险检测 API 文档

> 协议：HTTP REST
> 基础路径：/api/risk
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

本地六类规则风险检测（不调模型）；结果存 `risk_records`，用户处理状态独立保存，原始结果不可变。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/risk/checks | POST | 发起风险检测 | 实例解锁 |
| 2 | /api/risk/records | GET | 检测记录列表 | 实例解锁 |
| 3 | /api/risk/records/{record_id} | GET | 记录详情 | 实例解锁 |
| 4 | /api/risk/records/{record_id}/findings/{finding_id} | PATCH | 设置问题处理状态 | 实例解锁 |
| 5 | /api/risk/records/{record_id} | DELETE | 删除记录 | 实例解锁 |

### 共享结构：风险记录（`serialize_risk_record`）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 记录 ID |
| type | String | 固定 `"risk_check"` |
| created_at | String | 创建时间 |
| resume_id | Integer | 版本 ID |
| resume_name | String \| null | 版本名称 |
| raw_revision / structure_revision | Integer | 创建时版本 |
| rule_version | String | 规则版本 |
| results | Object | 检测结果：`{...原 results_json 字段（六类规则与等级合计等）, findings: [...]}`；findings 每项为原问题对象 + `state`（已核实/计划修改/忽略/null）+ `note`（String）+ `decided_at`（String\|null） |
| input_snapshot | Object | `{sections, unrecognizedSegments}` 输入快照 |
| finding_states | Object | finding_id → `{state, note, decided_at}` |
| input_stale | Boolean | 简历内容已变化（读取时标记） |

---

## POST /api/risk/checks — 发起风险检测

**入口**：`create_risk_check`
**鉴权**：需要（实例解锁）
**描述**：对当前有效结构化简历执行本地风险规则并创建记录。前置：已选版本、已解析、结构不过期（否则 409）。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 新建的风险记录（见共享结构） |

---

## GET /api/risk/records — 记录列表

**入口**：`list_risk_records`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本的风险记录。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | 风险记录数组；无版本时 `[]` |
| resume_id | Integer \| null | 当前版本 ID |
| resume_name | String \| null | 当前版本名称 |

---

## GET /api/risk/records/{record_id} — 记录详情

**入口**：`get_risk_record`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 风险记录全字段 |

---

## PATCH /api/risk/records/{record_id}/findings/{finding_id} — 设置问题状态

**入口**：`update_risk_finding_state`
**鉴权**：需要（实例解锁）
**描述**：设置/清除单条问题的用户处理状态与备注；不改写原始检测结果。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |
| Path | finding_id | String | 是 | 问题 ID |

**请求体（`RiskFindingStateInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| state | String \| null | 否 | Literal：`已核实` / `计划修改` / `忽略`；null=清除 | 处理状态 |
| note | String \| null | 否 | max_length=500 | 备注 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 更新后的风险记录 |

---

## DELETE /api/risk/records/{record_id} — 删除记录

**入口**：`delete_risk_record`
**鉴权**：需要（实例解锁）
**描述**：删除记录（连同输入快照）；随版本删除与清空全部数据级联清理。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |
