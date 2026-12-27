# ATS 检测 API 文档

> 协议：HTTP REST
> 基础路径：/api/ats、/api/exports/ats-record
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

本地规则检测简历 ATS 适配度（不调模型、不外发、不建任务）；四维评分与整改建议存 `ats_records`；整改写回镜像建议处理事务模式。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/ats/checks | POST | 发起 ATS 检测 | 实例解锁 |
| 2 | /api/ats/checks/temp-file | POST | 上传临时版式文件并检测 | 实例解锁 |
| 3 | /api/ats/records | GET | 检测记录列表 | 实例解锁 |
| 4 | /api/ats/records/{record_id} | GET | 检测记录详情 | 实例解锁 |
| 5 | /api/ats/records/{record_id} | DELETE | 删除记录 | 实例解锁 |
| 6 | /api/ats/suggestions/apply | POST | 整改逐条接受/拒绝/编辑 | 实例解锁 |
| 7 | /api/exports/ats-record | POST | 导出单条记录 PDF | 实例解锁 |

### 共享结构：ATS 记录（`serialize_ats_record`）

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 记录 ID |
| type | String | 固定 `"ats_check"` |
| created_at | String | 创建时间 |
| resume_id | Integer | 版本 ID |
| resume_name | String \| null | 版本名称 |
| raw_revision / structure_revision | Integer | 创建时版本 |
| source | Object | 分析中的来源描述（analysis.source） |
| source_kind | String | `text_only` / `retained` / `temp` |
| source_name | String \| null | 版式来源名称 |
| analysis | Object | 分析结果 JSON（含四维评分、remediations 数组等；内容契约见 ats_rules <!-- TODO: 待确认 -->） |
| input_snapshot | Object | `{sections, unrecognizedSegments}` 输入快照（无原文） |
| remediation_states | Object | remediation_id → `{state, decided_at}` |
| remediations | Array\<Object\> | 整改建议（analysis.remediations 每项 + `state`（pending/accepted/rejected/edited）+ `decided_at` + `conflict`（{blocked, reason}）） |
| input_stale | Boolean | 简历内容已变化 |
| source_stale | Boolean | 所用保留源文件被改/换/删 |

---

## POST /api/ats/checks — 发起检测

**入口**：`create_ats_check`
**鉴权**：需要（实例解锁）
**描述**：对当前结构化简历做一次本地检测并创建记录。前置：已保存、已解析且结构不过期（否则 409）。

### 请求参数

**请求体（`AtsCheckInput`，可选，缺省 = `{}`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| source | String | 否 | Literal：`auto`（默认）/ `retained` / `text_only` | 版式来源：auto=保留源文件回退纯文本；retained=强制保留文件（无则 409）；text_only=强制纯文本 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 新建的 ATS 记录（见共享结构） |

---

## POST /api/ats/checks/temp-file — 临时文件检测

**入口**：`create_ats_check_temp`
**鉴权**：需要（实例解锁）
**描述**：multipart 上传临时版式文件（不入库为保留源文件），以该文件版式执行检测（source_kind=temp）。

### 请求参数

**multipart/form-data**

| 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- |
| file | File | 是 | 版式文件（PDF/DOCX 等） |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | 新建的 ATS 记录 |

---

## GET /api/ats/records — 记录列表

**入口**：`list_ats_records`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本的检测记录。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| records | Array\<Object\> | ATS 记录（见共享结构）；无版本时 `[]` |
| resume_id | Integer \| null | 当前版本 ID |
| resume_name | String \| null | 当前版本名称 |

---

## GET /api/ats/records/{record_id} — 记录详情

**入口**：`get_ats_record`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| record | Object | ATS 记录全字段 |

---

## DELETE /api/ats/records/{record_id} — 删除记录

**入口**：`delete_ats_record`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | record_id | String | 是 | 记录 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## POST /api/ats/suggestions/apply — 整改写回

**入口**：`apply_ats_remediations`
**鉴权**：需要（实例解锁）
**描述**：accept/edit 写回章节标题与条目文本（合并一次保存+一条历史）；reject 只翻状态；版式问题（图片/表格/字体）不写回；冲突整体阻止。

### 请求参数

**请求体（`AtsSuggestionApplyInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| actions | Array\<Object\> | 是 | min_length=1；同记录同建议重复 → 422 | 动作列表 |

**actions 项（`AtsSuggestionActionInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| record_id | String | 是 | 须存在（404） | ATS 记录 ID |
| suggestion_id | String | 是 | 须在 analysis.remediations 中 | 整改建议 ID |
| action | String | 是 | `accept` / `reject` / `edit` | 动作 |
| text | String \| null | 否 | max_length=50000 | edit 必填 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| wrote | Boolean | 是否产生结构写入 |
| states | Object | 更新后的整改状态映射 |
| history_added | Integer | 0 或 1 |
| resume | Resume | （仅 wrote=true）写入后的简历内容 |

错误：404 记录不存在；409 冲突（目标被删/版本不匹配/结构过期等中文提示）。

---

## POST /api/exports/ats-record — 导出记录 PDF

**入口**：`export_ats_record`
**鉴权**：需要（实例解锁）
**描述**：单条 ATS 记录导出 PDF。

### 请求参数

**请求体（`AtsRecordExportPayload`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| record_id | String | 是 | 须存在 | 记录 ID |
| format | String | 否 | Literal `"pdf"`，默认 pdf | 格式 |

### 响应

二进制 PDF 流，`Content-Disposition: attachment; filename="offresume-ats-check.pdf"`。
