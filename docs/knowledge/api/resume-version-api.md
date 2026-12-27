# 简历版本 API 文档

> 协议：HTTP REST
> 基础路径：/api/resume-versions、/api/running-tasks、/api/clear-all
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/resume-versions | GET | 版本列表 | 实例解锁 |
| 2 | /api/resume-versions | POST | 新建版本 | 实例解锁 |
| 3 | /api/resume-versions/{version_id} | PUT | 更新版本元数据 | 实例解锁 |
| 4 | /api/resume-versions/{version_id} | DELETE | 删除版本（级联） | 实例解锁 |
| 5 | /api/resume-versions/{version_id}/select | POST | 选中版本 | 实例解锁 |
| 6 | /api/resume-versions/{version_id}/duplicate | POST | 复制版本 | 实例解锁 |
| 7 | /api/resume-versions/{version_id}/compare | GET | 与当前选中版本比较 | 实例解锁 |
| 8 | /api/resume-versions/{version_id}/deletion-impact | GET | 删除影响预览 | 实例解锁 |
| 9 | /api/resume-versions/import | POST | 导入简历文件创建版本 | 实例解锁 |
| 10 | /api/resume-versions/{version_id}/source-file | GET | 源文件元信息 | 实例解锁 |
| 11 | /api/resume-versions/{version_id}/source-file/content | GET | 下载源文件 | 实例解锁 |
| 12 | /api/resume-versions/{version_id}/source-file | DELETE | 删除源文件 | 实例解锁 |
| 13 | /api/running-tasks | GET | 全局在途任务列表 | 实例解锁 |
| 14 | /api/clear-all | DELETE | 清空全部数据 | 实例解锁 |

### 共享响应结构

**Version（`serialize_version`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 版本 ID |
| name | String | 版本名称（库内加密） |
| job_category | String \| null | 默认岗位类别（8 类之一，见 index 枚举） |
| target_role | String \| null | 目标职位（加密） |
| industry | String \| null | 目标行业（加密） |
| company | String \| null | 目标公司（加密） |
| is_selected | Boolean | 是否当前选中版本 |
| is_blank | Boolean | 原文为空 |
| is_stale | Boolean | 结构化内容过期（原文已改未重解析） |
| profile_source | Object \| null | 档案生成来源快照（含读取端派生状态；非档案生成为 null），详见 `profile_generate` 定义 |
| created_at | String | 创建时间（ISO 8601） |
| updated_at | String | 更新时间（ISO 8601） |

**Resume（`serialize`，当前简历/简历内容）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| rawText | String | 原始简历文本 |
| sections | Array\<Object\> | 结构化模块数组（`{type,title,entries[]}`，来自解析 JSON） |
| unrecognizedSegments | Array\<String\> | 未识别内容片段 |
| parseStatus | String | `not_parsed` / `parsed` / 失败态等（DB 列 parse_status） |
| parseError | String \| null | 解析错误信息（加密列） |
| rawRevision | Integer | 原文版本号（原文每次变更 +1） |
| structureRevision | Integer | 结构版本号（结构每次写入 +1，乐观锁） |
| parsedFromRawRevision | Integer | 本次解析基于的原文版本 |
| isStale | Boolean | 结构是否过期（`parsedFromRawRevision != rawRevision`） |

---

## GET /api/resume-versions — 版本列表

**入口**：`list_resume_versions`
**鉴权**：需要（实例解锁）
**描述**：返回全部简历版本与当前选中 ID。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| versions | Array\<Version\> | 版本数组 |
| selected_id | Integer \| null | 当前选中版本 ID；无版本时 null |

---

## POST /api/resume-versions — 新建版本

**入口**：`create_resume_version`
**鉴权**：需要（实例解锁）
**描述**：创建空白简历版本（原文默认空串）。

### 请求参数

**请求体（`ResumeVersionCreateInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| name | String | 是 | max_length=200 | 版本名称（同版本内唯一性由应用层校验） |
| job_category | String \| null | 否 | max_length=40 | 默认岗位类别 |
| target_role | String \| null | 否 | max_length=200 | 目标职位 |
| industry | String \| null | 否 | max_length=200 | 目标行业 |
| company | String \| null | 否 | max_length=200 | 目标公司 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| version | Version | 新建的版本 |

---

## PUT /api/resume-versions/{version_id} — 更新版本元数据

**入口**：`update_resume_version`
**鉴权**：需要（实例解锁）
**描述**：部分更新版本名称/岗位元数据（不改原文与结构）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 版本 ID |

**请求体（`ResumeVersionUpdateInput`）**——全部字段可选，缺省保持原值：

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| name | String \| null | 否 | max_length=200 | 版本名称 |
| job_category | String \| null | 否 | max_length=40 | 默认岗位类别 |
| target_role | String \| null | 否 | max_length=200 | 目标职位 |
| industry | String \| null | 否 | max_length=200 | 目标行业 |
| company | String \| null | 否 | max_length=200 | 目标公司 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| version | Version | 更新后的版本 |

---

## DELETE /api/resume-versions/{version_id} — 删除版本（级联）

**入口**：`delete_resume_version` → `delete_version_with_cascade`
**鉴权**：需要（实例解锁）
**描述**：取消该版本在途任务并级联删除记录（优化/诊断/匹配/ATS/风险/面试/求职文档/岗位目标/历史/源文件/候选等）。至少保留一份版本，否则 409；删除选中版本后自动选中最近更新的剩余版本。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 版本 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |
| cancelled_running_tasks | Integer | 被取消的在途任务数 |
| selected_id | Integer \| null | 删除后新的选中版本 ID（未切换时 null） |

错误：404 版本不存在；409 仅剩一份版本。

---

## POST /api/resume-versions/{version_id}/select — 选中版本

**入口**：`select_resume_version`
**鉴权**：需要（实例解锁）
**描述**：切换当前选中版本（其余取消选中）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 版本 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| version | Version | 选中的版本 |

---

## POST /api/resume-versions/{version_id}/duplicate — 复制版本

**入口**：`duplicate_resume_version`
**鉴权**：需要（实例解锁）
**描述**：复制版本（含原文/结构/元数据；不复制源文件与记录）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 被复制的版本 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| version | Version | 新副本 |

---

## GET /api/resume-versions/{version_id}/compare — 版本比较

**入口**：`compare_resume_version` → `compare_version_rows`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本（base）与路径版本（other）的模块/条目/原文差异。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 对照版本 ID（base 固定为当前选中版本） |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| base | Object | 选中版本比较元信息（`version_compare_meta`：id、name、raw/structure revision 等，详见函数定义） |
| other | Object | 对照版本比较元信息 |
| modules | Array\<Object\> | 模块差异：`{type, title, status: added\|removed\|modified\|unchanged, entries:[{status: added\|removed\|modified\|unchanged, base_text, other_text}]}` |
| raw_text | Object | 原文差异：`{changed: Boolean, ops: [...]}`（行级 diff 操作） |

---

## GET /api/resume-versions/{version_id}/deletion-impact — 删除影响预览

**入口**：`resume_version_deletion_impact`
**鉴权**：需要（实例解锁）
**描述**：删除该版本将级联影响的各类记录与任务计数。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 版本 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| version | Version | 被删版本 |
| is_last | Boolean | 是否为最后一份版本（删除将被拒绝） |
| optimization_records | Integer | 优化记录数 |
| diagnosis_records | Integer | 诊断记录数 |
| matching_records | Integer | 匹配记录数 |
| ats_records | Integer | ATS 记录数 |
| risk_records | Integer | 风险记录数 |
| interview_records | Integer | 面试记录数 |
| tasks | Integer | 关联生成任务数 |
| running_tasks | Integer | 其中在途任务数 |
| input_snapshots | Integer | 任务输入快照数（= tasks） |
| edit_history | Integer | 修改历史条数 |
| source_file | Boolean | 是否保留了导入源文件 |

---

## POST /api/resume-versions/import — 导入简历文件

**入口**：`import_resume_file`
**鉴权**：需要（实例解锁）
**描述**：multipart 上传简历文件，解析后创建新版本；可选保留源文件（≤20MB）。

### 请求参数

**multipart/form-data**

| 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- |
| file | File | 是 | 简历文件（上传） |
| keep_source | Form(Boolean) | 否 | 是否保留源文件，默认 false |
| version_name | Form(String) \| null | 否 | 版本名称；缺省由文件名/内容推导 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| version | Version | 新建版本 |
| resume | Resume | 解析后的简历内容（结构见共享 Resume） |

---

## GET /api/resume-versions/{version_id}/source-file — 源文件元信息

**入口**：`get_resume_source_file`
**鉴权**：需要（实例解锁）
**描述**：返回保留的导入源文件元数据（不含内容）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 版本 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| source_file | Object \| null | `{"filename","size","content_type","created_at"}`；未保留文件时 null（端点返回 404） |

---

## GET /api/resume-versions/{version_id}/source-file/content — 下载源文件

**入口**：`download_resume_source_file`
**鉴权**：需要（实例解锁）
**描述**：以原 content_type 返回文件二进制，`Content-Disposition` 附件下载。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 版本 ID |

### 响应

二进制文件流（`Response`），非 JSON。

---

## DELETE /api/resume-versions/{version_id}/source-file — 删除源文件

**入口**：`delete_resume_source_file`
**鉴权**：需要（实例解锁）
**描述**：移除该版本保留的源文件。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | version_id | Integer | 是 | 版本 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |

---

## GET /api/running-tasks — 在途任务列表

**入口**：`list_running_tasks`
**鉴权**：需要（实例解锁）
**描述**：全局列出状态为 created/running 的生成任务。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| tasks | Array\<Object\> | `[{task_id, task_type, status, resume_id, resume_name}]` |
| count | Integer | 任务数 |

---

## DELETE /api/clear-all — 清空全部数据

**入口**：`clear_all_local_data`
**鉴权**：需要（实例解锁）
**描述**：删除全部业务数据（保留实例密码/设置），并取消在途任务；不受"至少保留一份版本"限制。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |
| cancelled_running_tasks | Integer | 被取消的在途任务数 |
