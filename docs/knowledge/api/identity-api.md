# 身份资料字段 API 文档

> 协议：HTTP REST
> 基础路径：/api/identity-fields
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

姓名、电话、邮箱、住址等直接身份信息；只由可信使用者手动维护，不从简历/档案自动提取；无历史版本（生成时按次保存字段快照）。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/identity-fields | GET | 字段列表 | 实例解锁 |
| 2 | /api/identity-fields | POST | 新建字段 | 实例解锁 |
| 3 | /api/identity-fields/{field_id} | PUT | 更新字段 | 实例解锁 |
| 4 | /api/identity-fields/{field_id} | DELETE | 删除字段 | 实例解锁 |
| 5 | /api/identity-fields/preview | POST | 身份放行预览 | 实例解锁 |

### 共享结构：Field（`serialize_identity_field`）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 字段 ID |
| kind | String | 类别：name / phone / email / address / other（见 index 枚举） |
| label | String | 展示名（kind=other 时为自定义名称，其余由 KIND_LABELS 推导：姓名/电话/邮箱/住址/其他） |
| value | String | 字段值（库内加密） |
| created_at | String | 创建时间 |
| updated_at | String | 更新时间 |

---

## GET /api/identity-fields — 字段列表

**入口**：`list_identity_fields`
**鉴权**：需要（实例解锁）

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| fields | Array\<Field\> | 按 ID 升序 |

---

## POST /api/identity-fields — 新建字段

**入口**：`create_identity_field`
**鉴权**：需要（实例解锁）
**描述**：创建身份字段；类别与内容由应用层校验（422 无效类别/空内容）。

### 请求参数

**请求体（`IdentityFieldCreateInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| kind | String | 是 | 须 ∈ {name, phone, email, address, other} | 类别 |
| value | String | 是 | max_length=500，strip 后非空 | 内容 |
| label | String \| null | 否 | max_length=64 | kind=other 时的自定义名称 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| field | Field | 新建字段 |

---

## PUT /api/identity-fields/{field_id} — 更新字段

**入口**：`update_identity_field`
**鉴权**：需要（实例解锁）
**描述**：部分更新内容/标签。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | field_id | Integer | 是 | 字段 ID |

**请求体（`IdentityFieldUpdateInput`）**——全部可选：

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| value | String \| null | 否 | max_length=500 | 新内容 |
| label | String \| null | 否 | max_length=64 | 新标签 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| field | Field | 更新后的字段 |

---

## DELETE /api/identity-fields/{field_id} — 删除字段

**入口**：`delete_identity_field`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | field_id | Integer | 是 | 字段 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## POST /api/identity-fields/preview — 身份放行预览

**入口**：`preview_identity_release`
**鉴权**：需要（实例解锁）
**描述**：以全部字段拼接的样例文本演示默认过滤与按次放行效果（不外发、不落库）。

### 请求参数

**请求体（`IdentityPreviewInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| allowed_ids | Array\<Integer\> | 否 | 默认 [] | 本次放行的字段 ID 列表 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| text | String | 过滤/放行后的样例文本 |
| released | Array\<Integer\> | 放行的字段 ID |
| filtered | Array\<Integer\> | 被过滤的字段 ID |
| fields | Array\<Object\> | `[{id, kind, label, released: Boolean, filtered: Boolean}]` |
