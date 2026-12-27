# 自定义模板 API 文档

> 协议：HTTP REST
> 基础路径：/api/templates
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

纯数据的生成偏好定义（名称、优化规则、关键词偏好、表达风格、格式版本）；不含动态字段、脚本或任务历史。敏感内容过闸门（confirm_sensitive）。导入默认未启用。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/templates | POST | 新建模板 | 实例解锁 |
| 2 | /api/templates | GET | 模板列表 | 实例解锁 |
| 3 | /api/templates/{template_id} | GET | 模板详情 | 实例解锁 |
| 4 | /api/templates/{template_id} | PUT | 编辑模板 | 实例解锁 |
| 5 | /api/templates/{template_id} | DELETE | 删除模板 | 实例解锁 |
| 6 | /api/templates/{template_id}/enable | POST | 启用模板 | 实例解锁 |
| 7 | /api/templates/{template_id}/disable | POST | 停用模板 | 实例解锁 |
| 8 | /api/templates/import | POST | 导入模板（multipart） | 实例解锁 |
| 9 | /api/templates/{template_id}/export | GET | 导出模板 JSON | 实例解锁 |
| 10 | /api/templates/{template_id}/snapshot | GET | 取内容快照 | 实例解锁 |

### 共享结构

**Template（`_template_response`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 模板 ID |
| name | String | 名称（加密） |
| optimization_rules | Array\<String\> | 优化规则列表 |
| keyword_preferences | Array\<String\> | 关键词偏好列表 |
| expression_style | String | 表达风格 |
| format_version | String | 格式版本（默认 `"1"`） |
| enabled | Boolean | 是否启用 |
| created_at / updated_at | String | 时间 |

**内容快照（`template_content_snapshot`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| template_id | Integer | 模板 ID |
| template_name | String | 名称 |
| format_version | String | 格式版本 |
| optimization_rules | Array\<String\> | 规则副本 |
| keyword_preferences | Array\<String\> | 关键词副本 |
| expression_style | String | 表达风格副本 |
| snapshot_at | String | 快照取得时间（ISO 8601） |

---

## POST /api/templates — 新建模板

**入口**：`create_template`
**鉴权**：需要（实例解锁）
**描述**：创建模板；敏感扫描过闸门（`confirm_sensitive`）。

### 请求参数

**请求体（`CustomTemplateInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| name | String | 是 | min_length=1, max_length=200 | 名称（同名冲突 → 409） |
| optimization_rules | Array\<String\> | 否 | 默认 [] | 优化规则 |
| keyword_preferences | Array\<String\> | 否 | 默认 [] | 关键词偏好 |
| expression_style | String | 否 | 默认 `""` | 表达风格 |
| confirm_sensitive | Boolean | 否 | 默认 false | 敏感内容确认标志 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| template | Template | 新建模板 |

错误：闸门拒绝返回 `{"error": ..., "message": ...}`；同名 409。

---

## GET /api/templates — 模板列表

**入口**：`list_templates`
**鉴权**：需要（实例解锁）

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| templates | Array\<Template\> | 全部模板 |

---

## GET /api/templates/{template_id} — 模板详情

**入口**：`get_template`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | template_id | Integer | 是 | 模板 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| template | Template | 模板详情 |

错误：404 模板不存在。

---

## PUT /api/templates/{template_id} — 编辑模板

**入口**：`update_template`
**鉴权**：需要（实例解锁）
**描述**：按合并后的最终内容过闸门与校验；缺省字段保持原值。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | template_id | Integer | 是 | 模板 ID |

**请求体（`CustomTemplateUpdateInput`）**——全部可选：

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| name | String \| null | 否 | min_length=1, max_length=200 | 新名称 |
| optimization_rules | Array\<String\> \| null | 否 | - | 新规则 |
| keyword_preferences | Array\<String\> \| null | 否 | - | 新关键词偏好 |
| expression_style | String \| null | 否 | - | 新表达风格 |
| confirm_sensitive | Boolean | 否 | 默认 false | 敏感确认 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| template | Template | 更新后的模板 |

---

## DELETE /api/templates/{template_id} — 删除模板

**入口**：`delete_template`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | template_id | Integer | 是 | 模板 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## POST /api/templates/{template_id}/enable — 启用

**入口**：`enable_template` → `_set_template_enabled`

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | template_id | Integer | 是 | 模板 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| template | Template | `enabled=true` 的模板 |

---

## POST /api/templates/{template_id}/disable — 停用

**入口**：`disable_template` → `_set_template_enabled`

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | template_id | Integer | 是 | 模板 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| template | Template | `enabled=false` 的模板 |

---

## POST /api/templates/import — 导入模板

**入口**：`import_template`
**鉴权**：需要（实例解锁）
**描述**：multipart 导入模板 JSON；三种模式：新建 / 另存为（new_name）/ 替换同名（confirm_replace，先看差异）。导入默认未启用。

### 请求参数

**multipart/form-data**

| 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- |
| file | File | 是 | 模板 JSON 文件 |
| mode | Form(String) | 否 | 导入模式（空串/新建/另存/替换语义，非法 → 400 `invalid_mode`） |
| new_name | Form(String) \| null | 否 | 另存为的新名称（缺省 → 400 `new_name_required`） |
| confirm_sensitive | Form(Boolean) | 否 | 敏感内容确认 |
| confirm_replace | Form(Boolean) | 否 | 替换确认（未确认 → 409 `replace_confirmation_required`，含 `existing_id` 与 `diff`） |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| template | Template | 导入/替换后的模板 |

错误：400 `invalid_mode` / 解析错误 / 409 `template_name_conflict`（含 `existing_id`、`diff` 模板差异）/ 404 无同名可替换。

---

## GET /api/templates/{template_id}/export — 导出模板

**入口**：`export_template`
**鉴权**：需要（实例解锁）
**描述**：导出模板定义为 JSON 文件（含 `X-OffResume-Export-Notice: external-file` 头）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | template_id | Integer | 是 | 模板 ID |

### 响应

JSON 文件流（`application/json`），`Content-Disposition: attachment; filename="offresume-template-{id}.json"`。

---

## GET /api/templates/{template_id}/snapshot — 内容快照

**入口**：`get_template_snapshot`
**鉴权**：需要（实例解锁）
**描述**：取得独立纯数据副本（任务创建时钉入参数用；此后模板编辑/删除不影响快照）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | template_id | Integer | 是 | 模板 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| snapshot | Object | 内容快照（见共享「内容快照」） |
