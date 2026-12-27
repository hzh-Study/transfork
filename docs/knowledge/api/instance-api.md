# 实例安全 API 文档

> 协议：HTTP REST
> 基础路径：/api/instance、/api/health
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/health | GET | 健康检查 | 否 |
| 2 | /api/instance/status | GET | 实例状态（初始化/锁定/迁移进度） | 否 |
| 3 | /api/instance/settings | GET | 查询闲置自动锁定设置 | 实例解锁 |
| 4 | /api/instance/settings | PUT | 更新闲置自动锁定设置 | 实例解锁 |
| 5 | /api/instance/password | POST | 首次设置实例密码 | 否 |
| 6 | /api/instance/password | PUT | 修改实例密码 | 实例解锁 |
| 7 | /api/instance/unlock | POST | 解锁实例 | 否 |
| 8 | /api/instance/lock | POST | 锁定实例并取消在途任务 | 否 |
| 9 | /api/instance/destroy | POST | 销毁实例全部数据 | 否 |

---

## GET /api/health — 健康检查

**入口**：`health`
**鉴权**：不需要
**描述**：存活探针。

### 请求参数

无。

### 响应（`dict[str, str]`）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| status | String | 固定值 `"ok"` |

---

## GET /api/instance/status — 实例状态

**入口**：`instance_status`
**鉴权**：不需要
**描述**：返回实例是否初始化、是否锁定、闲置超时设置与存量加密迁移进度；公开轮询端点（不计活动、可触发自动锁定检查）。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- |
| initialized | Boolean | 是 | 是否已设置实例密码 |
| locked | Boolean | 是 | 是否处于锁定状态（未初始化时为 false） |
| idle_timeout_minutes | Integer \| null | 是 | 闲置自动锁定分钟数；未初始化时 null |
| data_migration | String \| null | 是 | `"done"` / `"migrating"`；未初始化时 null。migrating 时闸门拒绝读写 |

---

## GET /api/instance/settings — 查询闲置设置

**入口**：`get_instance_settings`
**鉴权**：需要（实例解锁）
**描述**：查询闲置自动锁定时长。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- |
| idle_timeout_minutes | Integer | 是 | 闲置自动锁定分钟数 |

错误：未初始化 → 409 `{"error":"instance_not_initialized","message":"实例尚未设置密码。"}`

---

## PUT /api/instance/settings — 更新闲置设置

**入口**：`update_instance_settings`
**鉴权**：需要（实例解锁）
**描述**：更新闲置自动锁定时长。

### 请求参数

**请求体（`InstanceSettingsInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| idle_timeout_minutes | Integer | 是 | 须在常量 `IDLE_TIMEOUT_MIN_MINUTES`–`IDLE_TIMEOUT_MAX_MINUTES` 范围内，否则 422 | 闲置自动锁定分钟数 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| idle_timeout_minutes | Integer | 更新后的分钟数 |

错误：范围越界 → 422 `{"error":"idle_timeout_out_of_range",...}`；未初始化 → 409。

---

## POST /api/instance/password — 首次设置密码

**入口**：`setup_instance_password`
**鉴权**：不需要
**描述**：为未初始化的实例设置密码并完成存量加密迁移；已设置过则 409。

### 请求参数

**请求体（`InstancePasswordInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| password | String | 是 | min_length=1，且 ≥ `INSTANCE_PASSWORD_MIN_LENGTH` | 新密码 |
| confirmation | String | 是 | min_length=1，须与 password 一致 | 确认密码 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| initialized | Boolean | 固定 true |
| locked | Boolean | 固定 false（设置后处于解锁态） |

错误：已设置 → 409 `password_already_set`；不一致 → 400 `password_confirmation_mismatch`；过弱 → 400 `password_too_weak`；迁移失败 → 500 `encryption_migration_failed`。

---

## PUT /api/instance/password — 修改密码

**入口**：`change_instance_password`
**鉴权**：需要（实例解锁）
**描述**：校验当前密码后改为新密码。

### 请求参数

**请求体（`InstancePasswordChangeInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| current_password | String | 是 | min_length=1，须与当前密码匹配 | 当前密码 |
| new_password | String | 是 | min_length=1，≥ 最小长度 | 新密码 |
| confirmation | String | 是 | 须与 new_password 一致 | 确认新密码 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| changed | Boolean | 固定 true |

错误：400 `password_confirmation_mismatch` / `password_too_weak`；409 `instance_not_initialized`；401 `invalid_password`；锁定时 423。

---

## POST /api/instance/unlock — 解锁实例

**入口**：`unlock_instance`
**鉴权**：不需要（凭密码）
**描述**：密码解锁；连续错误触发限流（429）。解锁成功后执行存量加密迁移。

### 请求参数

**请求体（`InstanceUnlockInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| password | String | 是 | min_length=1 | 实例密码 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| locked | Boolean | 固定 false |

错误：未初始化 → 409；错误过多 → 429 `password_attempts_restricted`（含 `retry_after_seconds`）；密码错误 → 401 `invalid_password`；迁移失败 → 500。

---

## POST /api/instance/lock — 锁定实例

**入口**：`lock_instance`
**鉴权**：不需要（公开端点）
**描述**：立即锁定实例，取消全部在途任务。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| locked | Boolean | 固定 true |
| cancelled_running_tasks | Integer | 被取消的在途任务数 |

错误：未初始化 → 409 `instance_not_initialized`。

---

## POST /api/instance/destroy — 销毁实例数据

**入口**：`destroy_instance`
**鉴权**：不需要（凭确认短语）
**描述**：逐字确认后清空实例全部数据并回到未初始化状态。

### 请求参数

**请求体（`InstanceDestroyInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| confirmation | String | 是 | min_length=1，须逐字等于常量 `DESTROY_CONFIRMATION_PHRASE` | 销毁确认短语 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| destroyed | Boolean | 固定 true |
| initialized | Boolean | 固定 false（回到未初始化） |

错误：确认不匹配 → 400 `destroy_confirmation_mismatch`（message 内含应输入的短语）。
