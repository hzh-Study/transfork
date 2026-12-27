# 优化建议处理 API 文档

> 协议：HTTP REST
> 基础路径：/api/suggestions
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

优化建议的统一确认面：从优化记录派生建议、批量接受/拒绝/编辑写回简历（一次调用合并为一次结构保存与一条修改历史）。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/suggestions/pending | GET | 待处理建议列表 | 实例解锁 |
| 2 | /api/suggestions/apply | POST | 批量接受/拒绝/编辑 | 实例解锁 |

---

## GET /api/suggestions/pending — 待处理建议列表

**入口**：`list_pending_suggestions`
**鉴权**：需要（实例解锁）
**描述**：当前选中版本全部优化记录派生的建议及其处理状态与冲突标记，按模块顺序/条目序/记录时间排序。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| version | Object \| null | 当前版本（`serialize_version`）；无版本 null |
| suggestions | Array\<Object\> | 建议数组（见下） |
| counts | Object | `{pending, accepted, rejected, edited}` 各状态计数 |

**suggestions 项**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | String | 建议 ID（`{section_type}#{entry_index}`） |
| record_id | String | 来源优化记录 ID |
| record_type | String | operation_type |
| record_title | String | 记录标题（单条经历优化·…/全文润色·全部模块） |
| record_created_at | String | 记录创建时间（排序键） |
| resume_id | Integer \| null | 版本 ID |
| structure_revision | Integer | 记录结构版本 |
| section_type | String | 模块类型 |
| section_title | String | 模块中文名 |
| entry_index | Integer | 条目序号 |
| original_text | String | 原文 |
| proposed_text | String | 建议文本 |
| state | String | pending / accepted / rejected / edited |
| decided_at | String \| null | 处理时间 |
| conflict | Object | `{blocked: Boolean, reason: String\|null}` 冲突提示（版本不匹配/结构变化/条目被删等） |

---

## POST /api/suggestions/apply — 批量处理建议

**入口**：`apply_suggestion_actions`
**鉴权**：需要（实例解锁）
**描述**：逐条 accept/reject/edit；accept/edit 产生结构写入（合并为一次保存 + 一条修改历史），reject 只翻状态；任一冲突整体阻止（409/已保存状态不变）。

### 请求参数

**请求体（`SuggestionApplyInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| actions | Array\<Object\> | 是 | min_length=1；同 record_id+suggestion_id 不可重复（422） | 动作列表 |

**actions 项（`SuggestionActionInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| record_id | String | 是 | 须存在（404） | 优化记录 ID |
| suggestion_id | String | 是 | 须能在记录中派生 | 建议 ID |
| action | String | 是 | Literal：`accept` / `reject` / `edit` | 动作 |
| text | String \| null | 否 | max_length=50000 | edit 必填；accept 不带=采用建议文本 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| wrote | Boolean | 是否产生了结构写入 |
| states | Object | 更新后的处理状态映射（suggestion_id → {state, decided_at} 形态） |
| history_added | Integer | 新增修改历史条数（0 或 1） |
| resume | Resume | （仅 wrote=true）写入后的简历内容 |

错误：404 记录不存在；409 冲突（版本不匹配/结构变化/条目被删/结构过期，detail 为中文下一步提示）；422 重复建议。
