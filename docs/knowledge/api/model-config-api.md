# 模型配置 API 文档

> 协议：HTTP REST
> 基础路径：/api/model-configs
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/model-configs | GET | 模型配置列表 | 实例解锁 |
| 2 | /api/model-configs | POST | 新建模型配置 | 实例解锁 |
| 3 | /api/model-configs/{config_id} | PUT | 更新模型配置 | 实例解锁 |
| 4 | /api/model-configs/{config_id}/api-key | DELETE | 清除 API Key | 实例解锁 |
| 5 | /api/model-configs/{config_id}/select | POST | 选中为当前配置 | 实例解锁 |
| 6 | /api/model-configs/{config_id} | DELETE | 删除模型配置 | 实例解锁 |
| 7 | /api/model-configs/{config_id}/confirm-resume-outbound | POST | 确认向该服务外发简历 | 实例解锁 |
| 8 | /api/model-configs/{config_id}/test-connection | POST | 连通性测试 | 实例解锁 |

### 共享响应结构：Config（`model_config_response`）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 配置 ID |
| name | String | 配置名称（库内加密） |
| base_url | String | 模型服务 Base URL（库内加密） |
| model_name | String | 模型名（库内加密） |
| api_key_masked | String | 掩码展示（有密钥时 `"••••••••"`，否则 `""`） |
| has_api_key | Boolean | 是否已配置 API Key |
| needs_api_key_reconfigure | Boolean | 备份恢复后密钥不可恢复，需重新配置 |
| outbound_confirmed | Boolean | 是否已确认向当前 base_url 外发简历（恢复后不继承） |
| is_selected | Boolean | 是否为当前选中配置 |
| config_revision | Integer | 配置修订号（每次变更 +1，任务快照用） |
| connectivity_ok | Boolean \| null | 最近一次连通性测试结果；未测过为 null |
| connectivity_tested_at | String \| null | 最近测试时间（ISO 8601） |

---

## GET /api/model-configs — 配置列表

**入口**：`list_model_configs`
**鉴权**：需要（实例解锁）
**描述**：返回全部模型配置。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| configs | Array\<Config\> | 配置数组，结构见共享 Config |

---

## POST /api/model-configs — 新建配置

**入口**：`create_model_config`
**鉴权**：需要（实例解锁）
**描述**：新建模型配置；API Key 以部署密钥 Fernet 加密存储。

### 请求参数

**请求体（`ModelConfigInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| name | String | 是 | min_length=1, max_length=160 | 配置名称 |
| base_url | String | 是 | min_length=1, max_length=2048 | 模型服务地址 |
| model_name | String | 是 | min_length=1, max_length=256 | 模型名 |
| api_key | String \| null | 否 | max_length=4096 | API Key；null 表示暂不设置 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| config | Config | 新建的配置，结构见共享 Config |

---

## PUT /api/model-configs/{config_id} — 更新配置

**入口**：`update_model_config`
**鉴权**：需要（实例解锁）
**描述**：全量更新配置字段；config_revision 递增。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | config_id | Integer | 是 | 配置 ID |

**请求体（`ModelConfigInput`）**：同新建。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| config | Config | 更新后的配置 |

错误：配置不存在 → 404。

---

## DELETE /api/model-configs/{config_id}/api-key — 清除密钥

**入口**：`clear_model_config_api_key`
**鉴权**：需要（实例解锁）
**描述**：移除该配置的 API Key（保留其余字段）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | config_id | Integer | 是 | 配置 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| config | Config | 更新后的配置（`has_api_key=false`） |

---

## POST /api/model-configs/{config_id}/select — 选中配置

**入口**：`select_model_config`
**鉴权**：需要（实例解锁）
**描述**：设为当前选中配置（其余配置取消选中）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | config_id | Integer | 是 | 配置 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| config | Config | 选中的配置 |

---

## DELETE /api/model-configs/{config_id} — 删除配置

**入口**：`delete_model_config`
**鉴权**：需要（实例解锁）
**描述**：删除配置。若被选中配置删除等约束触发错误见下。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | config_id | Integer | 是 | 配置 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## POST /api/model-configs/{config_id}/confirm-resume-outbound — 外发确认

**入口**：`confirm_resume_outbound`
**鉴权**：需要（实例解锁）
**描述**：记录用户确认向该 base_url 外发简历内容（`consented_base_url`），是发起 AI 任务的前置门禁。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | config_id | Integer | 是 | 配置 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| config | Config | 确认后的配置（`outbound_confirmed=true`） |

---

## POST /api/model-configs/{config_id}/test-connection — 连通性测试

**入口**：`test_model_config_connection`
**鉴权**：需要（实例解锁）
**描述**：向 `base_url/chat/completions` 发最小测试请求（"Reply with exactly OK."，15 秒超时）；只落成功/失败状态与时间，不保存响应正文与密钥。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | config_id | Integer | 是 | 配置 ID |

### 响应

| 字段名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- |
| success | Boolean | 是 | 是否连通 |
| category | String | 是 | 结果摘要：连接成功 / 认证失败 / 服务暂不可用 / 连接超时 / 无法连接服务 / 接口响应格式不正确 |
| technical_detail | String \| null | 是 | 技术细节（如 `HTTP 401`、超时说明）；成功时 null |

错误：配置不存在 → 404；密钥无法解密 → 503。
