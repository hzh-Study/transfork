# 备份与恢复 API 文档

> 协议：HTTP REST
> 基础路径：/api/backup
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

全量备份为口令加密文件；恢复为替换式（先可选写替换前备份）。API Key 密文额外由源实例 password_hash 派生密钥封装——备份口令单独不能恢复模型密钥。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/backup/inventory | GET | 全量范围清单 | 实例解锁 |
| 2 | /api/backup/preview | POST | 备份文件预检 | 实例解锁 |
| 3 | /api/backup/create | POST | 创建备份 | 实例解锁 |
| 4 | /api/backup/restore | POST | 从备份恢复 | 实例解锁 |

---

## GET /api/backup/inventory — 全量范围清单

**入口**：`backup_inventory` → `backup_module.build_inventory`
**鉴权**：需要（实例解锁）
**描述**：每表行数 + 分类汇总，不含业务正文。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| scope | Array\<Object\> | `[{table: String, category: String, count: Integer}]` 每表行数（SCOPE_TABLES 顺序） |
| categories | Array\<Object\> | `[{category: String, count: Integer}]` 分类汇总 |
| total_rows | Integer | 总行数 |

---

## POST /api/backup/preview — 备份文件预检

**入口**：`preview_backup`
**鉴权**：需要（实例解锁）
**描述**：解密并检查备份文件元信息，同时计算若恢复将替换的当前数据量。

### 请求参数

**请求体（`BackupPathPassphraseInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| path | String | 是 | min_length=1, max_length=4096 | 备份文件路径 |
| passphrase | String | 是 | min_length=1, max_length=1024 | 备份口令 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| created_at | String | 备份创建时间 |
| format_version | Integer | 备份格式版本 |
| migrated_from | Integer \| null | 旧格式来源版本（需迁移时）；否则 null |
| backup_scope | Array | 备份内范围清单（table/category/count） |
| backup_categories | Array | 备份内分类汇总 |
| backup_total_rows | Integer | 备份总行数 |
| replacement_scope | Array | 当前实例将被替换的范围清单 |
| replacement_total_rows | Integer | 当前实例总行数 |

错误：口令错误/文件损坏 → 400（backup 错误码经 `backup_error_handler` 返回 `{"error","message"}`）。

---

## POST /api/backup/create — 创建备份

**入口**：`create_backup`
**鉴权**：需要（实例解锁）
**描述**：导出全量数据并写入目标路径；目标已存在不覆盖。

### 请求参数

**请求体（`BackupCreateInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| path | String | 是 | min_length=1, max_length=4096 | 备份目录路径（不存在/不可写 → 400） |
| passphrase | String | 是 | min_length=1, max_length=1024 | 备份口令 |
| confirmation | String | 是 | 须与 passphrase 一致 | 确认口令 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| path | String | 生成的备份文件路径 |
| created_at | String | 创建时间 |
| format_version | Integer | 格式版本 |
| total_rows | Integer | 总行数 |
| scope | Array | 范围清单 |
| categories | Array | 分类汇总 |

错误：409 `backup_file_exists`（已存在文件）；400 `backup_path_invalid`。

---

## POST /api/backup/restore — 从备份恢复

**入口**：`restore_backup`
**鉴权**：需要（实例解锁）
**描述**：解密备份并整体替换当前数据；可选先用本次口令写替换前备份；恢复后会话失效需重新解锁。

### 请求参数

**请求体（`BackupRestoreInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| path | String | 是 | max_length=4096 | 备份文件路径 |
| passphrase | String | 是 | max_length=1024 | 备份口令 |
| source_instance_password | String \| null | 否 | max_length=1024 | 源实例密码（恢复 API Key 分层封装用）；不提供则配置标记需重新配置 |
| pre_replace_backup_path | String \| null | 否 | max_length=4096 | 替换前备份写入路径（同备份口令加密） |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| restored | Boolean | 固定 true |
| sessions_invalidated | Boolean | 固定 true（须重新解锁） |
| cleanup | Object | 恢复后清理统计 <!-- TODO: 待确认（backup 模块返回结构） --> |
| api_keys_recovered | Boolean | 成功恢复的 API Key 数 >0 标志 |
| api_keys_reconfigure_required | Boolean | 是否有配置需重新配置密钥 |
| pre_replace_backup_path | String \| null | 替换前备份文件路径；未启用时 null |
| format_version | Integer | 恢复的备份格式版本 |
| migrated_from | Integer \| null | 需迁移时的来源版本 |

错误：口令/文件错误 → `{"error","message","restored":false}`；恢复失败 → 500 `backup_restore_failed`（目标数据保持不变）。
