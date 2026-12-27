# 职业档案 API 文档

> 协议：HTTP REST
> 基础路径：/api/career-profile
> 入口类：`backend/app/main.py`（FastAPI 全局 app）

六种主类型（work_experience / project_experience / skill / certificate / award / education）长期维护的职业事实；状态 draft → pending → verified；编辑已核实条目回到 pending。编辑使用 revision 乐观锁。

---

## 接口列表

| 序号 | 路径 | 方法 | 功能 | 需要鉴权 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | /api/career-profile/entries | POST | 新建条目 | 实例解锁 |
| 2 | /api/career-profile/entries | GET | 条目列表（筛选） | 实例解锁 |
| 3 | /api/career-profile/entries/{entry_id} | GET | 条目详情 | 实例解锁 |
| 4 | /api/career-profile/entries/{entry_id} | PUT | 更新条目 | 实例解锁 |
| 5 | /api/career-profile/entries/{entry_id}/status | POST | 变更状态 | 实例解锁 |
| 6 | /api/career-profile/entries/{entry_id}/history | GET | 条目历史列表 | 实例解锁 |
| 7 | /api/career-profile/entries/{entry_id}/history/{history_id} | GET | 历史详情 | 实例解锁 |
| 8 | /api/career-profile/entries/{entry_id}/history/{history_id}/restore | POST | 恢复历史 | 实例解锁 |
| 9 | /api/career-profile/entries/{entry_id}/sources | POST | 添加来源关系 | 实例解锁 |
| 10 | /api/career-profile/entries/{entry_id}/delete-impact | GET | 删除影响预览 | 实例解锁 |
| 11 | /api/career-profile/entries/{entry_id} | DELETE | 删除条目 | 实例解锁 |
| 12 | /api/career-profile/entries/{entry_id}/merge | POST | 用户驱动合并 | 实例解锁 |
| 13 | /api/career-profile/entries/batch | POST | 批量状态/标签/删除 | 实例解锁 |
| 14 | /api/career-profile/extract | POST | 从简历提取候选 | 实例解锁 |
| 15 | /api/career-profile/candidates | GET | 候选列表 | 实例解锁 |
| 16 | /api/career-profile/candidates/{candidate_id} | PATCH | 编辑候选 | 实例解锁 |
| 17 | /api/career-profile/candidates/{candidate_id}/confirm | POST | 确认候选 | 实例解锁 |
| 18 | /api/career-profile/candidates/{candidate_id}/discard | POST | 放弃候选 | 实例解锁 |
| 19 | /api/career-profile/generate/preview | POST | 档案生成简历预览 | 实例解锁 |
| 20 | /api/career-profile/generate | POST | 档案生成新简历 | 实例解锁 |

### 共享结构

**Entry（`serialize_career_entry`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 条目 ID |
| entry_type | String | 六种类型之一（见 index 枚举） |
| status | String | draft / pending / verified |
| selectable | Boolean | 是否可供下游生成任务选择（= verified） |
| revision | Integer | 并发编辑版本号（每次写入 +1） |
| title | String \| null | 标题 |
| body | String \| null | 正文 |
| time_start / time_end | String \| null | 起止时间 |
| org | String \| null | 组织/公司/学校 |
| tags | Array\<String\> | 标签数组 |
| source_note | String \| null | 来源备注 |
| evidence | String \| null | 证据/指标口径 |
| created_at / updated_at | String | 时间 |
| sources | Array\<Object\> | （仅详情/带来源接口）`[{id, resume_id, source_name, note, source_status, created_at}]` |

**Candidate（`serialize_career_candidate`）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| id | Integer | 候选 ID |
| resume_id | Integer | 来源版本 ID |
| origin | String | `structured` / `unrecognized` |
| entry_type | String \| null | 六种类型或 null（未归类） |
| state | String | `active` / `confirmed` / `discarded` |
| title / body / time_start / time_end / org | String \| null | 内容字段 |
| tags | Array\<String\> | 标签 |
| source_note | String \| null | 来源备注 |
| source_text | String \| null | 提取来源片段快照 |
| created_at / updated_at | String | 时间 |

**草稿（`assemble_draft`，generate/preview 返回）**

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| modules | Array\<Object\> | `[{type, title, entries: [{entry_id, text, origin: profile\|identity\|manual}]}]` 仅有内容的模块 |
| mapping | Array\<Object\> | `[{entry_id, entry_type, module, title}]` 条目→模块映射（module 可 null=未识别） |
| order | Object | `{modules: [type...], entries: {module: [entry_id...]}}` |
| identity_fields | Array | 身份快照条目（`{field_id, kind, label, value}` 形态，见 identity 快照原语） |
| unrecognized | Array\<String\> | 无主模块/手动无模块文本 |
| manual_additions | Array\<Object\> | `[{module, text}]` |
| job_target | Object \| null | 定向生成时的目标回显 `{position_name, jd, company}` |

---

## POST /api/career-profile/entries — 新建条目

**入口**：`create_career_entry`
**鉴权**：需要（实例解锁）
**描述**：默认 draft 状态；疑似重复（同类型且标题或组织相同）只在响应中提示，绝不自动合并。

### 请求参数

**请求体（`CareerEntryInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| entry_type | String | 是 | max_length=40，须 ∈ 六类型否则 400 | 条目类型 |
| title | String \| null | 否 | max_length=300 | 标题 |
| body | String \| null | 否 | max_length=30000 | 正文 |
| time_start / time_end | String \| null | 否 | max_length=40 | 起止时间 |
| org | String \| null | 否 | max_length=300 | 组织 |
| tags | Array\<String\> \| null | 否 | max_length=50 | 标签 |
| source_note | String \| null | 否 | max_length=2000 | 来源备注 |
| evidence | String \| null | 否 | max_length=5000 | 证据 |
| status | String \| null | 否 | max_length=20，须 ∈ {draft,pending,verified}；缺省 draft | 初始状态 |
| expected_revision | Integer \| null | 否 | 创建时忽略 | 乐观锁（更新用） |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Entry | 新建条目 |
| duplicate_hints | Array\<Object\> | 疑似重复 `[{id, title, org, status}]`；无重复 `[]` |

---

## GET /api/career-profile/entries — 条目列表

**入口**：`list_career_entries`
**鉴权**：需要（实例解锁）
**描述**：多条件筛选（解密后应用层过滤）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 默认 | 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Query | entry_type | String | 否 | null | 按类型筛选 |
| Query | status | String | 否 | null | 按状态筛选 |
| Query | tags | String | 否 | null | 逗号分隔标签（AND） |
| Query | org | String | 否 | null | 组织模糊匹配 |
| Query | time_from | String | 否 | null | 时间下界 |
| Query | time_to | String | 否 | null | 时间上界 |
| Query | q | String | 否 | null | 全文关键词 |
| Query | selectable_only | Boolean | 否 | false | 仅已核实（可选）条目 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entries | Array\<Entry\> | 条目数组（不含 sources） |

---

## GET /api/career-profile/entries/{entry_id} — 条目详情

**入口**：`get_career_entry`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Entry | 详情（含 sources 数组） |

---

## PUT /api/career-profile/entries/{entry_id} — 更新条目

**入口**：`update_career_entry`
**鉴权**：需要（实例解锁）
**描述**：整体更新；编辑已核实条目回到 pending；携带不匹配的 expected_revision → 409。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |

**请求体（`CareerEntryInput`）**——同新建（status/expected_revision 语义见上）。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Entry | 更新后条目 |
| changed | Array\<String\> | 实际变化的字段名列表；无变化 `[]` |
| marked_references | Integer | 被标记 source_modified 的引用行数 |

---

## POST /api/career-profile/entries/{entry_id}/status — 变更状态

**入口**：`set_career_entry_status`
**鉴权**：需要（实例解锁）
**描述**：draft/pending/verified 互转（verified 编辑后回 pending 由更新接口处理）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |

**请求体（`CareerEntryStatusInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| status | String | 是 | max_length=20，须 ∈ {draft, pending, verified} | 目标状态 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Entry | 更新后条目 |
| changed | Boolean | 状态是否实际变化 |

---

## GET /api/career-profile/entries/{entry_id}/history — 历史列表

**入口**：`list_career_entry_history`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| history | Array\<Object\> | `[{id, summary, created_at}]` |

---

## GET /api/career-profile/entries/{entry_id}/history/{history_id} — 历史详情

**入口**：`get_career_entry_history`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |
| Path | history_id | Integer | 是 | 历史 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Object | `{id, summary, created_at, state}`；state 为完整快照 `{entry_type, status, title, body, time_start, time_end, org, tags, source_note, evidence}` |

---

## POST /api/career-profile/entries/{entry_id}/history/{history_id}/restore — 恢复历史

**入口**：`restore_career_entry_history`
**鉴权**：需要（实例解锁）
**描述**：整体回放历史快照（内容+状态），生成新历史并标记引用 source_modified。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |
| Path | history_id | Integer | 是 | 历史 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Entry | 恢复后条目 |
| marked_references | Integer | 被标记的引用行数 |

---

## POST /api/career-profile/entries/{entry_id}/sources — 添加来源

**入口**：`add_career_entry_source`
**鉴权**：需要（实例解锁）
**描述**：登记条目取自哪份简历版本。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |

**请求体（`CareerEntrySourceInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| resume_id | Integer | 是 | - | 来源简历版本 ID |
| note | String \| null | 否 | max_length=2000 | 用户补充说明 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Entry | 含 sources 的条目详情 |

---

## GET /api/career-profile/entries/{entry_id}/delete-impact — 删除影响

**入口**：`career_entry_delete_impact`
**鉴权**：需要（实例解锁）
**描述**：删除前展示引用、来源与历史计数。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Entry | 条目本体 |
| references | Array\<Object\> | `[{id, ref_kind: resume\|generation_record, ref_id, ref_label, ref_status}]` |
| sources | Array\<Object\> | `[{id, resume_id, source_name, source_status}]` |
| history_count | Integer | 历史条数 |

---

## DELETE /api/career-profile/entries/{entry_id} — 删除条目

**入口**：`delete_career_entry`
**鉴权**：需要（实例解锁）
**描述**：删除条目；引用行保留并标记 source_deleted。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 条目 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| deleted | Boolean | 固定 true |
| marked_references | Integer | 被标记 source_deleted 的引用行数 |

---

## POST /api/career-profile/entries/{entry_id}/merge — 用户驱动合并

**入口**：`merge_career_entry`
**鉴权**：需要（实例解锁）
**描述**：把 other 合入 target；内容逐字段由用户选择保留方，绝不自动合并。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | entry_id | Integer | 是 | 目标（保留方）条目 ID |

**请求体（`CareerEntryMergeInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| other_id | Integer | 是 | 须同类型且存在 | 被合并条目 ID |
| content | Object \| null | 否 | 字段名 → `"target"` / `"other"`；省略取 target | 内容字段选择 |
| sources | String \| null | 否 | max_length=10，`target`/`other`/`both`，默认 both | 来源关系保留方 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| entry | Entry | 合并后的目标条目 |
| merged_id | Integer | 被合并（删除）的条目 ID |
| content_changed | Boolean | 内容是否实际变化 |

---

## POST /api/career-profile/entries/batch — 批量操作

**入口**：`batch_career_entries`
**鉴权**：需要（实例解锁）
**描述**：批量状态/标签/删除；删除为两段式（先无 confirm 拿影响预览，再带 confirm 执行）。

### 请求参数

**请求体（`CareerBatchInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| action | String | 是 | `status` / `add_tags` / `remove_tags` / `delete` | 操作类型 |
| ids | Array\<Integer\> | 是 | min_length=1, max_length=100 | 目标条目 ID |
| status | String \| null | 否 | action=status 时必填且 ∈ 三状态 | 目标状态 |
| tags | Array\<String\> \| null | 否 | 标签操作时必填，max_length=50 | 标签集合 |
| confirm | Boolean | 否 | 默认 false | 删除确认标志 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| action | String | 回显操作类型 |
| executed | Boolean | 是否真正执行（delete 无 confirm 时 false=预览段） |
| items | Array\<Object\> | 逐项结果：`{id, ok, error?, before?, after?, preview?}`；预览段 preview=`{title, status, active_references, history_count, sources_count}`；状态/标签段 before/after 为前后值 |

---

## POST /api/career-profile/extract — 提取候选

**入口**：`extract_career_candidates`
**鉴权**：需要（实例解锁）
**描述**：从当前有效结构化简历本地提取候选（新一次提取重置整个候选批次），不调模型。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| resume_id | Integer | 来源版本 ID |
| resume_name | String | 版本名称 |
| raw_revision | Integer | 原文版本 |
| structure_revision | Integer | 结构版本 |
| candidates | Array\<Candidate\> | 新候选批次（全为 active） |

错误：无选中版本/未解析/结构过期 → 409/404。

---

## GET /api/career-profile/candidates — 候选列表

**入口**：`list_career_candidates`
**鉴权**：需要（实例解锁）
**描述**：当前候选批次（含 active/confirmed/discarded）。

### 请求参数

无。

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| candidates | Array\<Candidate\> | 候选数组 |

---

## PATCH /api/career-profile/candidates/{candidate_id} — 编辑候选

**入口**：`update_career_candidate`
**鉴权**：需要（实例解锁）
**描述**：仅 active 候选可编辑；null 字段不覆盖。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | candidate_id | Integer | 是 | 候选 ID |

**请求体（`CareerCandidatePatchInput`）**——全部可选：

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| entry_type | String \| null | 否 | 须 ∈ 六类型（指定未归类候选时用） | 主类型 |
| title / body / time_start / time_end / org | String \| null | 否 | - | 内容字段 |
| tags | Array\<String\> \| null | 否 | - | 标签 |
| source_note | String \| null | 否 | - | 来源备注 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| candidate | Candidate | 更新后候选 |

错误：409 候选已确认或已放弃；400 类型无效。

---

## POST /api/career-profile/candidates/{candidate_id}/confirm — 确认候选

**入口**：`confirm_career_candidate`
**鉴权**：需要（实例解锁）
**描述**：候选落为档案条目（结构化来源 → pending；unrecognized 来源 → draft；不自动 verified）。

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | candidate_id | Integer | 是 | 候选 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| candidate | Candidate | 状态变为 confirmed 的候选 |
| entry | Entry | 新建的档案条目 |

错误：409 非 active；未归类候选须先指定 entry_type（400）。

---

## POST /api/career-profile/candidates/{candidate_id}/discard — 放弃候选

**入口**：`discard_career_candidate`
**鉴权**：需要（实例解锁）

### 请求参数

| 位置 | 参数名 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| Path | candidate_id | Integer | 是 | 候选 ID |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| candidate | Candidate | 状态变为 discarded 的候选 |

---

## POST /api/career-profile/generate/preview — 生成简历预览

**入口**：`preview_profile_generate`
**鉴权**：需要（实例解锁）
**描述**：确定性拼装草稿，只读不落库、不调模型；调整选择后需重新请求。

### 请求参数

**请求体（`ProfileGenerateInput`）**

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| entry_ids | Array\<Integer\> | 是 | 非空；全部存在且 verified，否则 400 | 选择的条目（顺序即模块内顺序） |
| identity_field_ids | Array\<Integer\> | 否 | 默认 []；未知 id 400 | 携带身份字段 |
| module_overrides | Object | 否 | 键为条目 id 字符串，值为标准模块名（personal_info/education/work_experience/project_experience/skills/self_evaluation）；须指向已选条目 | 模块映射覆盖 |
| manual_additions | Array\<Object\> | 否 | `[{module: String\|null, text: String(max 30000)}]` | 手动添加内容 |
| job_target | Object \| null | 否 | `{position_name?, jd?, company?}` | 定向生成临时目标（仅预览回显） |

### 响应

草稿对象（结构见共享「草稿」）：`{modules, mapping, order, identity_fields, unrecognized, manual_additions, job_target}`。

---

## POST /api/career-profile/generate — 生成新简历

**入口**：`generate_resume_from_profile`
**鉴权**：需要（实例解锁）
**描述**：在预览同源门禁上创建新简历版本；固化档案生成来源快照、登记引用；带 job_target 时同事务创建岗位目标。绝不调用模型。

### 请求参数

**请求体（`ProfileGenerateCreateInput`）** = `ProfileGenerateInput` +：

| 字段名 | 类型 | 必填 | 校验规则 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| name | String | 是 | max_length=200 | 新简历版本名称 |

### 响应

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| version | Version | 新建简历版本（结构见 [resume-version-api.md](./resume-version-api.md)） |
| resume | Resume | 新版本简历内容 |
| job_target | Target \| null | 定向生成时创建的岗位目标；否则 null |
| profile_source | Object \| null | 固化的档案生成来源快照（kind/created_at/entries/identity_fields/manual_additions/module_order/entry_order/job_target/source） |
