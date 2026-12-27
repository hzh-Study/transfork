# OffResume MVP 代码地图探索笔记

> ⚠️ 行号为探索时快照：其后经重试/清理/超时/提示词等多轮修改已大量漂移，引用时以符号名（函数/路由字符串）定位为准。

仓库：`C:\Users\20992\Desktop\xm\code\transfork`（后端单文件 `backend/app/main.py` 共 1562 行）
探索日期：2026-12-19。所有 `file:line` 均相对仓库根。

---

## 1. 后端任务生命周期（backend/app/main.py）

### 1.1 generation_tasks 状态机

表模型：`GenerationTaskRow`（main.py:141-155）。字段：`task_type / status / raw_revision / config_id / config_revision / input_snapshot / operation_params / output_text / error_category / record_json / result_deleted_at`。
**没有** `created_at`、`updated_at`、`terminal_at` 之类的时间戳列 —— 这是 7 日清理的主要障碍（见 §5.2）。

`task_type` 取值：`entry_optimization`（main.py:721）、`full_resume_polish`（main.py:629）、`resume_diagnosis`（main.py:1074）。

出现的状态及写入者：

| 状态 | 谁写入 | 位置 |
|---|---|---|
| `created` | 创建端点 / retry 端点 | 693-730（optimization）、620-638（polish）、1067-1089（diagnosis）、1108-1118（retry） |
| `running` | run_* 后台函数开头 | 850-851（diagnosis）、964-965（optimization）。注意 `/start` 端点本身不写库，只 `asyncio.create_task`（1047、1180） |
| `succeeded` | run_* 保存记录成功后 | 945-947（diagnosis）、1026-1027（optimization） |
| `failed` | run_* 各失败分支 | 见下 |
| `cancelled` | cancel 端点、diagnosis 配置竞态、删除简历/清空 | 1190-1195、858-862、1361-1365、1386-1390、1331-1335 |
| `timeout` | **SSE 流端点**轮询超时后写 | 756-763（optimization events）、1159-1167（diagnosis events） |
| `result_deleted` | 删除记录端点 | 1271-1275（diagnosis）、1315-1319（optimization） |

`failed` 的具体分支：
- 配置已删除：853-857（diagnosis）、968-972（optimization）
- 凭据不可解密：867-871、979-981（`模型凭据不可用`）
- 保存结果时配置 revision 变了：930-933（diagnosis，`record_json=None`）、1015-1018（optimization）
- 保存结果时简历版本变化：**仅 diagnosis** 937-941（`简历版本已变化，无法关联诊断结果`，同时 `output_text=None`）
- HTTP/解析异常：949-957（diagnosis，`模型返回的诊断结果不完整或格式不可用`，清 output+record）、1029-1036（optimization，`模型服务未返回完整结果`，清 output）
- 模型 HTTP 错误状态码：995-1004（optimization，认证失败/模型服务错误，清 output）；diagnosis 流式 901-903 抛 ValueError 汇入 949

**终态集合**：`{succeeded, failed, cancelled, timeout}`（SSE 循环判停 753、1156；cancel 端点 1190、1331）；另有 `result_deleted` 视为可删除终态（`DELETE /api/generation-tasks` 1345-1346 只挡 `created/running`）。

### 1.2 保存成功记录的确切条件

**诊断**（run_diagnosis_task 845-957）：
1. 完成信号：SSE 流中收到 `data: [DONE]` 才置 `completed=True`（907-909）；否则抛 `模型未发送完成信号`（922-923）→ failed。
2. 内容完整：`extract_json_diagnosis`（785-842）严格校验三维度、分数区间、evidence 非空、issues 优先级排序、综合分=算术平均。
3. 配置版本：`config.config_revision == task.config_revision`（930），否则 failed 且 `record_json=None`。
4. 输入版本关联：`ResumeRow(id=1).raw_revision == task.raw_revision`（937），否则 failed、清 output。
5. 全部通过 → 插 `DiagnosisRecordRow`（943-944）、`output_text=None`（946）、写 `record_json`（947）、`succeeded`。

**优化/润色**（run_optimization_task 960-1036）：
1. 非流式一次响应；`content` 必须是非空字符串（1008-1009，否则 `模型响应没有完整内容`）。
2. 保存时配置 revision 校验（1015-1018），失败清 output。
3. **没有** raw_revision 关联校验（对比 diagnosis 937）—— 规格 US61「输入版本可关联」对优化任务只靠创建时快照，不复查当前简历。
4. 通过 → 插 `OptimizationRecordRow`（1023-1024）、`output_text=content`（1025）、`succeeded`（1026）、`record_json`（1027）。

### 1.3 失败/取消/超时对部分输出（output_text）的处理

- diagnosis 流式过程持续把增量写入 `output_text`（919-921）；失败清（956）、成功清（946）、取消清（1192-1194，同时清 record_json）、timeout 清（1163-1164，同时清 record_json）。
- optimization 非流式，running 期间 output 为空；失败清（1002、1018、1035）；取消清 output 但**不清 record_json**（1331-1335）—— 与 diagnosis cancel 不对称；SSE timeout 清 output **也不清 record_json**（760-761 对比 1163-1164）—— 不对称点。
- 创建任务时 output_text 默认 None。

### 1.4 超时配置

**没有任何环境变量**。全部硬编码：
- SSE 轮询循环：`for _ in range(120)` + `asyncio.sleep(0.25)` = 30 秒（745/755、1148/1158）。**timeout 状态只有当客户端连着 SSE 时才会被写入** —— 没有独立的后台 watchdog。
- 模型请求 httpx 超时 `timeout=30.0`（899、993）—— 超时抛 `httpx.TimeoutException`（属 `httpx.HTTPError`）→ 被捕获成 **failed**（949、1029），不是 timeout。
- 连接测试 15.0（537）。
无 `asyncio.timeout` / `wait_for`。规格 US65「超时由部署环境配置」**未实现**。

### 1.5 config_revision 竞态校验点

| 时机 | diagnosis | optimization/polish |
|---|---|---|
| 请求发出前 | ✅ 858-862：revision 不一致 → **cancelled**（`模型配置在请求发出前已变更`）；配置删除 → failed 853-857 | ❌ 无 revision 检查，仅检查配置存在（967-972）—— 规格 US71 对优化任务**未实现** |
| 保存结果前 | ✅ 930-933 → failed | ✅ 1015-1018 → failed |
| 创建时 | 记录 `config.config_revision`（1077、724、632） | 同左 |
| retry 时 | 绑定当前所选配置的新 revision（1116） | 无 retry 端点 |

### 1.6 重试端点（关键缺口证据）

**已有** `POST /api/diagnosis-tasks/{task_id}/retry`（main.py:1092-1128），完整行为：
1. 任务必须存在且 `task_type == "resume_diagnosis"`（1096-1097，否则 404）。
2. **只接受 `status == "failed"`**（1098-1099，否则 409 `只有失败的诊断任务可以重试`）。cancelled/timeout/result_deleted 均不可重试。
3. 取**当前 is_selected 的配置**（1100-1101），不是原任务的 config_id；无选中 → 409。
4. 检查 API Key 存在（1104-1105）、外发确认 `consented_base_url == base_url`（1106-1107）。
5. 复制 `raw_revision / input_snapshot / operation_params`，写新 config_id/config_revision，`status="created"`，新 uuid（1108-1118）。
6. 返回 `{task_id, status, retried_from, input_snapshot, service, config_revision}`（1121-1128）。
7. **不校验当前简历 raw_revision 是否仍匹配** —— 简历已改时，重试任务会跑到保存阶段才 failed（937-941）。

**optimization tasks：没有 retry 端点**（路由清单见下）。**polish tasks：也没有**（polish 复用 optimization-tasks 的 GET/events/start/cancel，但无 retry）。

完整路由清单（main.py，@app 行号）：
```
410 GET/417 POST /api/model-configs          436 PUT /{id}   465 DELETE /{id}/api-key
478 POST /{id}/select    492 DELETE /{id}     510 POST /{id}/confirm-resume-outbound
522 POST /{id}/test-connection
600 POST /api/resume-polish-preview           620 POST /api/resume-polish-tasks
693 POST /api/optimization-tasks              733 GET  /api/optimization-tasks/{id}
742 GET  /api/optimization-tasks/{id}/events  1039 POST /api/optimization-tasks/{id}/start
1325 POST /api/optimization-tasks/{id}/cancel
1051 POST /api/diagnosis-preview              1067 POST /api/diagnosis-tasks
1092 POST /api/diagnosis-tasks/{id}/retry     1131 GET  /api/diagnosis-tasks/{id}
1145 GET  /api/diagnosis-tasks/{id}/events    1172 POST /api/diagnosis-tasks/{id}/start
1184 POST /api/diagnosis-tasks/{id}/cancel
1199 GET /api/results     1222 GET /api/diagnosis-records    1244 GET /api/optimization-records
1263 DELETE /api/diagnosis-records/{id}   1281 GET /api/diagnosis-records/{id}
1290 GET /api/optimization-records/{id}   1307 DELETE /api/optimization-records/{id}
1339 DELETE /api/generation-tasks/{task_id}    1352 DELETE /api/resume/current
1380 DELETE /api/clear-all    1406 GET /api/health
1412 GET/1419 PUT /api/resume/current   1455 PUT /source   1472 PUT /structured
1490 POST /parse-preview    1509 PUT /replace    1537 POST /parse
```

### 1.7 start / cancel 行为

- `POST /api/optimization-tasks/{id}/start`（1039-1048）：404 无任务；状态非 `created` 时**幂等返回当前状态不启动**（1045-1046）；否则 `asyncio.create_task(run_optimization_task)`，返回 `running`。diagnosis 同构（1172-1181）。
- `POST /api/optimization-tasks/{id}/cancel`（1325-1336）：非终态 → `cancelled` + 清 output + `用户已取消`；**不清 record_json**（diagnosis cancel 清，1192-1194）。已是终态则原样返回。
- 迟到结果丢弃：run_* 在保存前复查 `status in {cancelled, succeeded}` 直接 return（928、1013）；流式增量写入前复查 cancelled（917-918）。规格 US69/70 基本满足。

### 1.8 7 天清理 / 过期快照

**完全不存在**。全仓 grep `retention|cleanup|purge|expire|timedelta|days=` 只命中 `expire_on_commit=False`（main.py:26）。未 import `timedelta`（main.py:8 只有 datetime/timezone）。`result_deleted_at` 列（155、迁移 311-315）只在删除记录时写入（1275、1319），**从未被读取做过期判断**。失败/取消/超时任务的 `input_snapshot` 会无限期保留。→ 规格 US78-80、US126 未实现，即缺口 B。

### 1.9 SSE /events 行为

- 两个端点：`GET /api/optimization-tasks/{id}/events`（742-765）、`GET /api/diagnosis-tasks/{id}/events`（1145-1169）。**没有**全局 `/events`。
- 实现是 0.25s 轮询 DB 的生成器，事件类型：`event: status`（每拍）与 `event: error`（任务不存在，749/1152）。payload 含 `task_id/status/output/error_category`（diagnosis 还带 `record`，1154）。
- **不支持 Last-Event-ID**：无 `id:` 字段、无 resume 逻辑；断线重连会从头再轮询（幂等，因为每拍都是全量状态快照）。超时写入也发生在这里（756-763、1159-1167）。
- 前端断线处理：EventSource `onerror` → UI 标 `disconnected`（ResumeIntakeView 85-88、160-163；DiagnosisView 121-126），诊断页有「恢复最近诊断任务」按钮（133-140、180，但只能恢复**已保存 record** 的任务，取 `records[0].task_id`）。

### 1.10 三个 DELETE 端点

- `DELETE /api/generation-tasks/{task_id}`（1339-1349）：404 无；`created/running` → 409 `只能删除已进入终态的任务`；否则直接删行。**不联动记录表**（正常路径记录已先被删成 result_deleted）。
- `DELETE /api/resume/current`（1352-1377）：把 created/running 任务标 cancelled（清 output/record，`简历已被删除`）→ 删**全部** optimization_records、diagnosis_records、generation_tasks → 删简历。返回 `cancelled_running_tasks` 计数。
- `DELETE /api/clear-all`（1380-1403）：同上取消运行任务（`本地数据已清空`），额外删 **model_configs 全部**、全部记录/任务、简历。返回计数。

---

## 2. 前端任务 UI（frontend/src）

文件全景（仅 16 个源文件）：
```
src/App.vue  src/main.ts  src/router.ts  src/style.css
src/components/AppNavigation.vue
src/stores/resume.ts                    ← 唯一 store（简历域），任务状态不是 store，是视图内 ref
src/domain/{resume-api,model-config-api,optimization-api,diagnosis-api,results-api,resume}.ts
src/views/{ResumeIntakeView,DiagnosisView,ModelConfigsView,ResultsView}.vue
```

路由（router.ts:7-15）：`/` 简历录入、`/diagnosis` 全文诊断、`/settings/models` 模型配置、`/results` 结果记录。

- **优化任务 UI**：`views/ResumeIntakeView.vue`
  - 单条优化：`beginOptimization`（47-58）→ 对话框（template 312 行，单个 el-dialog）→ `confirmOptimization`（60-92：confirmResumeOutbound → createOptimizationTask → startOptimizationTask → EventSource `optimizationEventsUrl`）。
  - 全文润色：`beginFullResumePolish`（101-122，先 `previewFullResumePolish`）→ 对话框（313 行）→ `confirmFullResumePolish`（139-167）。
  - API：`domain/optimization-api.ts`（create 50、preview 54、createPolish 58、get 62、start 66、eventsUrl 70、cancel 74）。
- **润色任务**：同文件同对话框（polish 复用 optimization-tasks API），无独立视图。
- **诊断任务 UI**：`views/DiagnosisView.vue` + `domain/diagnosis-api.ts`。
- **结果列表/详情**：`views/ResultsView.vue`（列表 133-139、详情 aside 141-157、导出 142-151、删除对话框 160-166）+ `domain/results-api.ts`。
- **删除/清空视图**：`ResumeIntakeView.vue` 头部按钮（294 行）+ 确认对话框（315-327）+ `confirmDeleteResume/confirmClearAll`（270-289）；单条记录删除在 ResultsView（72-87）。

### 2.1 诊断重试现状

- `retryDiagnosisTask` 定义于 `frontend/src/domain/diagnosis-api.ts:79-81`，**全仓 grep 无任何组件调用** —— 死代码。
- **没有重试按钮 UI**。DiagnosisView 只有：取消任务（142-149 / template 233）、恢复最近诊断任务（133-140 / 180）。
- 发起重试前的输入与配置预览：**不存在**（诊断首次发起有预览对话框 218-237，但重试路径没有）。

### 2.2 优化/润色失败后的 UI

- 对话框在 `status` 非终态时只显示：任务状态文本 + `error_category` 红字 + 「关闭」按钮（ResumeIntakeView 312、313 行的 `<template v-else>` 分支）。
- **缺**：重试按钮、断线重连入口、失败后展示原输入/模型配置预览（规格 US76）、timeout/cancelled 的区分文案（直接显示后端状态英文串）。
- 诊断对话框失败时同样只有状态+错误类别+取消/关闭（DiagnosisView 225-235），无重试。

### 2.3 失败状态与错误类别展示

- 通用：直接渲染后端 `error_category`（如 `模型服务未返回完整结果`、`认证失败`）到 `role="alert"`（ResumeIntakeView 312/313；DiagnosisView 118、226）。状态显示英文枚举原文（`failed`/`timeout`/`disconnected`）。
- 唯一有分类映射的是连接测试：ModelConfigsView.vue:85 `连接失败：${result.category}` + 技术详情折叠（e2e model-config.spec.ts:119-121 断言「查看技术错误详情」与脱敏）。
- 没有面向用户的错误分类→下一步建议映射表（规格 US66 只做了半截）。

---

## 3. E2E 测试（frontend/e2e，6 个 spec 共 16 个用例）

| 文件 | 用例数 | 用户旅程 | 后端依赖 |
|---|---|---|---|
| `resume-intake.spec.ts` | 8 | 录入/Markdown 导入/空内容拦截/解析失败重试/结构编辑自动保存/保存失败草稿/重解析过期确认/导入替换确认 | **纯 mock**：`page.route` 拦截 `**/api/resume/current**`（18-59），不依赖 FastAPI |
| `model-config.spec.ts` | 1 | 多配置管理、连接测试最小请求与错误脱敏、编辑/删除/选中 | **真实后端**：model-configs CRUD + 加密（需 `OFFRESUME_ENCRYPTION_KEY` + MySQL），spec 内起受控 OpenAI 兼容服务（16-51） |
| `full-resume-polish.spec.ts` | 1 | 润色预览→发送→过滤身份信息→保留未识别内容→请求体断言 | **真实后端**（15-47 起模型服务；需 resume+config+polish 端点全通） |
| `diagnosis.spec.ts` | 2 | ① 预览→三维证据→记录保存→请求体断言；② 信息不足不计算综合分 | **真实后端**（15-103 流式模型 fixture） |
| `results.spec.ts` | 1 | 结果页 unified `/api/results` 展示 | 需 `/api/results`（mock 有）；**断言 bug**：`expect(['optimization','diagnosis']).toContain(record.type)`（14 行）与真实类型 `entry_optimization/full_resume_polish/resume_diagnosis` 不符 —— 有记录时真实后端下会失败，空记录时通过 |
| `delete-and-clear.spec.ts` | 3 | 删除单条记录/删除当前简历/清空全部 | 全部带 `test.skip` 守卫（13-15、41-44、63-66）：无数据/无 API 时跳过。mock-api 下仅第 3 条（clear-all）可跑，①②因 mock 无记录/无简历而 skip |

**纯 mock 可跑**：resume-intake（8）+ delete-and-clear 第 3 条 + results（弱断言）。
**依赖真实 FastAPI+MySQL**：model-config、full-resume-polish、diagnosis（4 条）—— 即 issue 文件里反复标注「本机缺少 Python/Docker 未验收」的部分。

### 3.1 scripts/mock-api.mjs 端点对照

提供（监听 127.0.0.1:18080，内存态）：
- resume：GET/PUT/DELETE `/api/resume/current`、POST `/parse`、POST `/parse-preview`、PUT `/replace`、PUT `/source`
- model-configs：GET/POST/PUT/select/api-key DELETE/DELETE/confirm-resume-outbound/test-connection（全套）
- results、optimization-records（GET/GET id/DELETE）、diagnosis-records（GET/GET id/DELETE）
- optimization-tasks：POST /start /events（单帧 SSE）/cancel
- diagnosis：POST preview、POST tasks /start /events /cancel
- DELETE `/api/clear-all`、GET `/api/health`

**缺**（对照 §1.6 路由清单）：
- `PUT /api/resume/current/structured`（结构化自动保存 —— mock e2e 中若走真 proxy 会 404，目前靠 page.route 绕过）
- `POST /api/resume-polish-preview`、`POST /api/resume-polish-tasks`（润色全程）
- `GET /api/optimization-tasks/{id}`、`GET /api/diagnosis-tasks/{id}`（恢复任务）
- `POST /api/diagnosis-tasks/{id}/retry`（诊断重试）
- `DELETE /api/generation-tasks/{task_id}`
- （未来）`POST /api/optimization-tasks/{id}/retry`

### 3.2 运行配置

- `playwright.config.ts`（16 行）：`testDir: ./frontend/e2e`、baseURL `http://127.0.0.1:5173`、webServer `npm run dev`。
- `scripts/run-mock-e2e.mjs`（15 行）：设 `API_PROXY_TARGET=http://127.0.0.1:18080` 与 `MOCK_API=1`（**MOCK_API 全仓无其他消费方**，死变量），spawn mock-api，再跑 `npx playwright test`。
- `vite.config.ts:11`：proxy `/api` → `process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000'`。
- npm scripts：`test:e2e`（真后端）、`test:e2e:mock`（package.json）。

---

## 4. 运行环境相关

- **DATABASE_URL** 默认值（main.py:21-24）：`mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume?charset=utf8mb4`（`create_async_engine` pool_pre_ping，25）。
- **OFFRESUME_ENCRYPTION_KEY**（29-39）：**惰性必需** —— 缺失时 `encryption_fernet()` 抛 RuntimeError；影响面：创建/更新配置带 api_key → 503（422-424、454-457）、test-connection 解密 → 503（531-534）、后台任务解密失败 → failed `模型凭据不可用`（867-871、979-981）。**应用本身可无 key 启动**（lifespan 不触碰加密）。
- **mock OpenAI 兼容服务**：没有独立脚本；只内嵌在 3 个 spec 的 fixture 里（model-config 16-51、full-resume-polish 15-47、diagnosis 15-103，均为 `node:http createServer`）。`scripts/mock-api.mjs` 是 **API mock，不是模型 mock**。
- **Python 测试**：无 `tests/`、无 conftest、无 pytest 依赖；`pyproject.toml` 只有 ruff 配置。`backend/requirements.txt` 仅运行依赖。
- **验收脚本**：无 acceptance 脚本；只有 `npm run test:e2e` / `test:e2e:mock` / `lint` / `typecheck`。
- **.scratch/offresume-mvp/**：只有 `spec.md`（207 行）+ `issues/01..08`，**没有其他笔记**。未勾选项集中在：issue 04 line 19-20（失败任务重试 UI、7 日保留）、issue 05/06（真实后端验收）、issue 08 line 15（删除/清空真实后端验收）。
- **git log --oneline -20**：`aa9315a docs: baseline` → ticket 01-08 各一条 feat + merge → 最新 `e27aa4d chore: add linting, CI, mock API, and navigation improvements`。工作轨迹是按票顺序落地，最新提交刚加了 mock API 与导航。

---

## 5. 两个缺口的实现建议落点

### 5.1 缺口 A：优化/润色任务重试（参照 diagnosis retry）

**后端**（main.py，建议放在 1039 `/start` 附近或紧邻 1128 diagnosis retry 之后）：
```
POST /api/optimization-tasks/{task_id}/retry
```
镜像 1092-1128 的六步：
1. 任务存在且 `task_type in {"entry_optimization", "full_resume_polish"}` → 否则 404（polish 与 optimization 共用 generation_tasks，一个端点覆盖两类，前端 polish 对话框也复用 optimization-api）。
2. 只接受 `status == "failed"` → 否则 409（与 diagnosis 措辞对齐；若规格要求 timeout 也可重试，扩展接受集合时要同步改 1098）。
3. 取 `is_selected` 配置 → 409；查 api_key → 409；查 `consented_base_url == base_url` → 409。
4. 复制 `raw_revision / input_snapshot / operation_params`，新 config_id/config_revision，`status="created"`。
5. commit，返回 `{task_id, status, retried_from, input_snapshot, service, config_revision}`。
6. **建议补**：校验当前简历 `raw_revision` 是否仍等于 `previous.raw_revision`（diagnosis retry 没做，导致重试可能到保存阶段才失败 —— 这是顺手可修的既有缺陷）。

**前端**：
- `frontend/src/domain/optimization-api.ts`：新增 `retryOptimizationTask(taskId)`（照抄 diagnosis-api.ts:79-81 的 fetch 封装）。
- `frontend/src/views/ResumeIntakeView.vue`：
  - 优化对话框（template 312 行）与润色对话框（313 行）在 `optimizationTask/polishTask.status === 'failed'` 时渲染「重试」按钮；
  - 点击前展示重试预览（US76）：原 `input_snapshot`（优化任务创建返回值里有，但运行后 ref 里只剩 output——需在 confirm 时把 task 的 input_snapshot/service/config_revision 存下来）+ 当前选中模型配置；
  - 复用现有 EventSource 流程：retry 返回新 task_id 后走 start + events（同 confirmOptimization 60-92 的后半段，建议抽函数）。
- **顺手接上诊断重试死代码**：`DiagnosisView.vue` 失败分支加同样按钮，调用 `retryDiagnosisTask`（diagnosis-api.ts:79）。
- `scripts/mock-api.mjs`：加 `POST /api/optimization-tasks/{id}/retry`（返回 created 新任务）+ `POST /api/diagnosis-tasks/{id}/retry`，否则 mock e2e 无法覆盖。
- E2E：可在 `full-resume-polish.spec.ts` 或新 spec 加「模型服务 500 → failed → 重试 → 成功」旅程（其 fixture 已有 `setFailure` 模式可参考 model-config.spec.ts:27-31）。

### 5.2 缺口 B：7 日清理（lifespan 内实现）

**前置改造 —— 缺终态时间戳**：`generation_tasks` 只有 `result_deleted_at`（155）。需要新列（如 `terminal_at VARCHAR(40) NULL`）：
- 迁移照抄 lifespan 既有模式（304-382）：`SHOW COLUMNS ... LIKE 'terminal_at'` → 无则 `ALTER TABLE ... ADD COLUMN`（同 313-315、341-344 的写法）。
- 写入点 = 所有终态写入者：failed 各分支（853、867、930、937、949、968、979、995、1015、1029）、cancelled（858、1190、1331、1361、1386）、timeout（759、1161）、`result_deleted` 可继续用现成 `result_deleted_at`（1275、1319）。**建议抽一个 `finalize_task(task, status, category)` 小函数**统一写 terminal_at，避免 14 处漏写。
- 存量行：迁移时可 `UPDATE generation_tasks SET terminal_at = ... WHERE terminal_at IS NULL`（MVP 可先留 NULL = 永不清理或立即清理，需定策略）。

**lifespan 清理逻辑**（在 380 迁移完成后、`yield` 前启动，382 dispose 前取消）：
1. **启动即清一次**：`DELETE FROM generation_tasks WHERE status IN ('failed','cancelled','timeout','result_deleted') AND terminal_at < cutoff`；cutoff = `now - timedelta(days=OFFRESUME_RETENTION_DAYS)`。
2. **周期任务**：`asyncio.create_task(purge_loop())`，例如每小时一轮；lifespan 收尾 `task.cancel()`（放在 381 `yield` 与 382 `engine.dispose()` 之间）。注意 `result_deleted` 用 `result_deleted_at` 比较，其余用 `terminal_at`。
3. **不要清**：`succeeded` 任务（record_json 指向已保存记录，且 DiagnosisView「恢复最近任务」依赖它）；`created/running`（可能是进行中的任务）。

**环境变量**：`OFFRESUME_RETENTION_DAYS`，默认 `7`（规格 US78 固定 7 天；给 env 出口便于测试）。建议同时导出 `OFFRESUME_PURGE_INTERVAL_MINUTES` 默认 60。注意与现有 `DATABASE_URL`/`OFFRESUME_ENCRYPTION_KEY` 命名风格一致，读取放模块顶部（21-39 附近）。

**如何测试**：
- 无 Python 环境的现实约束下（issue 文件反复提及本机缺 Python/Docker）：
  1. **可测路径**：`DATABASE_URL` 支持任意 SQLAlchemy URL → 测试可用 `sqlite+aiosqlite:///...` 起真实 lifespan（若装得上 aiosqlite），直接构造 failed 任务 + 过期 terminal_at，断言行被清、succeeded 行保留；
  2. `OFFRESUME_RETENTION_DAYS=0` 时启动即清，便于手工验收；
  3. E2E 层面 mock-api.mjs 可模拟一个「清理后任务 404」的场景，但那测的是 mock 不是真逻辑 —— 真清理只能靠后端集成测试或手工 SQL 断言；
  4. 迁移列存在性可用现有 e2e 冒烟间接覆盖（应用能启动即迁移成功）。

### 5.3 风险与既有缺陷清单（实现时注意）

1. **optimization 缺请求发出前的 config_revision 竞态取消**（对比 858-862）—— 规格 US71 只在 diagnosis 实现；做 retry 端点时可顺带在 `run_optimization_task` 请求前补检查（967-972 之后）。
2. **optimization 保存时缺 raw_revision 关联校验**（对比 937-941）—— US61 对优化不完整。
3. **cancel/timeout 清理不对称**：optimization cancel 不清 record_json（1331 vs 1192）；optimization SSE timeout 不清 record_json（760 vs 1163）。
4. **timeout 只在有 SSE 客户端时才可能发生**，且 httpx 30s 超时会落成 failed 而非 timeout —— 验收「超时」用例时要区分这两条路径。
5. **results.spec.ts:14 类型断言与真实后端不符**，真实后端有记录时该用例会红。
6. **mock-api 缺 structured/polish/retry/generation-tasks DELETE 端点** —— 补 retry 功能时必须同步加，否则 `test:e2e:mock` 覆盖不到。
7. **diagnosis retry 不校验简历版本**（1092-1128 无 ResumeRow 检查）—— 新 optimization retry 建议比它更严。
8. 任务状态没有时间戳列 —— 7 日清理必须先加列 + 终态写入点改造，工作量集中在 main.py。
