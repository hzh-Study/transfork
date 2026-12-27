# 当前简历与修改历史 API 文档

> 协议：HTTP REST
> 基础路径：/api/resume/current
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

「当前简历」= 当前选中的简历版本（`is_selected=true`）。所有写接口带乐观锁字段（raw_revision / structure_revision），不匹配返回 409。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/resume/current | GET | 获取当前简历 | 实例解锁 |
| 2 | /api/resume/current | PUT | 保存原文（触发解析） | 实例解锁 |
| 3 | /api/resume/current/source | PUT | 仅保存原文文本 | 实例解锁 |
| 4 | /api/resume/current/structured | PUT | 保存结构化编辑 | 实例解锁 |
| 5 | /api/resume/current/replace | PUT | 整体替换原文（清结构） | 实例解锁 |
| 6 | /api/resume/current/parse-preview | POST | 解析预览（不落库） | 实例解锁 |
| 7 | /api/resume/current/parse | POST | 重新解析 | 实例解锁 |
| 8 | /api/resume/current/history | GET | 修改历史列表 | 实例解锁 |
| 9 | /api/resume/current/history/{entry_id} | GET | 历史条目详情 | 实例解锁 |
| 10 | /api/resume/current/history/{entry_id}/restore | POST | 恢复历史状态 | 实例解锁 |
| 11 | /api/resume/current | DELETE | 删除当前版本 | 实例解锁 |
| 12 | /api/exports/resume-document | POST | 导出简历 PDF/DOCX | 实例解锁 |

共享结构 Version / Resume 见 [resume-version-api.md](./resume-version-api.md)；历史条目结构见下。

### 共享结构：HistoryEntry（`serialize_history_entry`）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 历史条目 ID |
| resume_id | Integer | 所属版本 ID |
| summary | String | 变更摘要（如"手动编辑结构化简历：…"） |
| created_at | String | 写入时间（ISO 8601） |
| structure_revision | Integer | 写入后的结构版本号 |

---

## GET /api/resume/current — 获取当前简历

**入口**：`get_current_resume`
**鉴权**：需要（实例解锁）
**描述**：返回当前选中版本的完整简历内容。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume | Resume \| null | 无选中版本时为 null，否则结构见共享 Resume |

---

## PUT /api/resume/current — 保存原文

**入口**：`save_current_resume`
**鉴权**：需要（实例解锁）
**描述**：保存原文文本并触发结构解析；空状态首次保存可携带版本名称。

### 请求参数

**请求体（`RawResumeInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| raw_text | String | 是 | max_length=100000 | 原始简历文本 |
| raw_revision | Integer \| null | 否 | - | 期望原文版本（乐观锁）；null 时不要求 |
| structure_revision | Integer \| null | 否 | - | 期望结构版本（乐观锁） |
| staged_import | Boolean | 否 | 默认 false | 标记为暂存导入（不立即解析等语义，见实现） |
| version_name | String \| null | 否 | max_length=200 | 空状态首次保存时携带的版本名称 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume | Resume | 保存后的简历内容 |

错误：409 版本不匹配（内容已在其他位置修改）。

---

## PUT /api/resume/current/source — 仅保存原文文本

**入口**：`save_source_text`
**鉴权**：需要（实例解锁）
**描述**：只写入原文（与 PUT /api/resume/current 同入参），供分步保存场景。

### 请求参数

同 `RawResumeInput`（见上）。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume | Resume | 保存后的简历内容 |

---

## PUT /api/resume/current/structured — 保存结构化编辑

**入口**：`save_structured_resume`
**鉴权**：需要（实例解锁）
**描述**：保存手动结构化编辑（整体替换 sections），结构版本 +1，并生成一条修改历史。

### 请求参数

**请求体（`StructuredResumeInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| sections | Array\<Object\> | 是 | - | 结构化模块数组 `{type,title,entries[]}` |
| raw_revision | Integer | 是 | 须等于当前原文版本，否则 409 | 乐观锁：原文版本 |
| structure_revision | Integer | 是 | 须等于当前结构版本，否则 409 | 乐观锁：结构版本 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume | Resume | 保存后的简历内容（structureRevision 递增） |

---

## PUT /api/resume/current/replace — 整体替换

**入口**：`replace_current_resume`
**鉴权**：需要（实例解锁）
**描述**：以新原文整体替换（清空结构化解析状态，等待重解析）。

### 请求参数

同 `RawResumeInput`（见上）。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume | Resume | 替换后的简历内容 |

---

## POST /api/resume/current/parse-preview — 解析预览

**入口**：`preview_parse_resume`
**鉴权**：需要（实例解锁）
**描述**：对入参原文做本地解析并返回结果，不写库。

### 请求参数

同 `RawResumeInput`（`raw_text` 必填；revision 字段仅用于一致性校验）。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume | Object | 解析预览结果（同 Resume 形态：sections / unrecognizedSegments / parseStatus 等） |

---

## POST /api/resume/current/parse — 重新解析

**入口**：`retry_parse_current_resume`
**鉴权**：需要（实例解锁）
**描述**：对当前原文重新执行解析（过期结构修复入口）。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume | Resume | 重新解析后的内容 |

---

## GET /api/resume/current/history — 修改历史列表

**入口**：`list_resume_history`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本的全部修改历史（不设上限）。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| history | Array\<HistoryEntry\> | 按写入顺序返回 |

---

## GET /api/resume/current/history/{entry_id} — 历史条目详情

**入口**：`get_resume_history_entry`
**鉴权**：需要（实例解锁）
**描述**：返回单条历史及其完整状态快照。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 历史条目 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Object | HistoryEntry 全字段 + `state`（Object：`{sections: [...], unrecognizedSegments: [...]}` 完整结构快照） |

---

## POST /api/resume/current/history/{entry_id}/restore — 恢复历史状态

**入口**：`restore_resume_history_entry`
**鉴权**：需要（实例解锁）
**描述**：整体回放该历史快照为当前结构化内容（不改原文），结构版本 +1，并新增一条历史（可再次恢复）。过期结构化内容（原文已改）不可恢复。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 历史条目 ID |

**请求体（`HistoryRestoreInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| raw_revision | Integer | 是 | 须等于当前原文版本，否则 409 | 乐观锁 |
| structure_revision | Integer | 是 | 须等于当前结构版本，否则 409 | 乐观锁 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume | Resume | 恢复后的简历内容 |
| entry | HistoryEntry | 本次恢复新增的历史条目 |

错误：409 内容已修改 / 409 过期结构化内容不可恢复。

---

## DELETE /api/resume/current — 删除当前版本

**入口**：`delete_current_resume` → `delete_version_with_cascade`
**鉴权**：需要（实例解锁）
**描述**：删除当前选中版本（级联语义同 DELETE /api/resume-versions/{version_id}）。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |
| cancelled_running_tasks | Integer | 被取消的在途任务数 |
| selected_id | Integer \| null | 删除后新的选中版本 ID |

错误：409 至少保留一份版本。

---

## POST /api/exports/resume-document — 导出简历文档

**入口**：`export_resume_document`
**鉴权**：需要（实例解锁）
**描述**：把当前结构化简历或一条完整全文优化记录导出为单栏标准 PDF/DOCX；过期/未解析内容、单条优化记录、诊断记录与原始文本不可导出。

### 请求参数

**请求体（`ResumeDocumentExportPayload`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| format | String | 是 | Literal：`pdf` / `docx` | 导出格式 |
| source | String | 是 | Literal：`current_resume` / `full_optimization` | 来源 |
| record_id | String \| null | 否 | source=full_optimization 时必填 | 全文优化记录 ID |

### 响应

二进制文件流（`Response`），`Content-Disposition: attachment; filename="<名称>.<format>"`；media_type 依格式为 PDF 或 DOCX。
