# 后端验收报告：offresume-mvp 未勾选项（api-acceptance）

- 仓库：`C:/Users/20992/Desktop/xm/code/transfork`（分支 `integration/offresume-mvp`）
- 日期：2026-12-20
- 范围：`.scratch/offresume-mvp/issues/` 中 01、02、04、05、06 的未勾选验收条（共 7 项）
- 方式：真实 FastAPI + MySQL 8.0 验收；模型边界用可控 OpenAI 兼容 mock 服务
  （`backend/tests/mock_openai_server.py`，模式：正常完成 / 截断（无 `[DONE]`、非法 JSON）/ HTTP 500 / 慢响应 / 慢速流 / 挂起流）
- 测试文件（仅新增 `backend/tests/` 下文件，未改产品代码与 conftest 语义）：
  - `test_acceptance_restart_persistence.py`（ticket01 第6条）
  - `test_acceptance_resume_durability.py`（ticket02 第5条）
  - `test_acceptance_task_lifecycle.py`（ticket04 第7、9条，ticket05 第5条，ticket06 第6条）
  - `test_acceptance_retention.py`（ticket04 第10条）
  - `mock_openai_server.py`（验收辅助：mock 模型服务）

## 测试命令与结果

```
.venv/Scripts/python.exe -m pytest -q
=> 1 failed, 48 passed in 136.79s（共收集 49 项；唯一失败为下文 DEFECT-1 产品缺陷）

.venv/Scripts/python.exe -m ruff check backend/
=> All checks passed!
```

进程清理：验收期间仅在 127.0.0.1:8001 起过 uvicorn 子进程，测试结束已全部终止
（`netstat` 确认 8001 无监听）；8000 开发后端与 mysqld 未触碰。
改动文件清单（git status）：仅上述 5 个 `backend/tests/` 新文件，无任何产品代码改动。

---

## 逐项验收结论

### 1. [ticket01 第6条] 可启动的应用与本地持久化；服务重启后已保存简历仍可查看 —— **PASS**

证据（`test_acceptance_restart_persistence.py::test_restart_keeps_saved_resume_visible`，6.30s）：

- 以 uvicorn 子进程启动：`python -m uvicorn app.main:app --port 8001`，
  `DATABASE_URL=...offresume_acc`，`OFFRESUME_ENCRYPTION_KEY` 读自 `offresume-env/enc.key`；
  `GET /api/health` → `{"status":"ok"}`。
- `PUT /api/resume/current`（含教育/工作/技能三模块原文）→ 200，`parseStatus=parsed`；
  `GET` 回读与写入内容逐字段一致（`rawText/rawRevision/structureRevision/sections`）。
- `proc.terminate()` 终止进程 → 端口释放、`GET /api/health` 连接失败（httpx 异常）。
- 重新拉起 uvicorn → 再次 `GET /api/resume/current`：
  - `after.rawText == RAW_RESUME` 且等于重启前快照；
  - `after.rawRevision == before.rawRevision`、`after.structureRevision == before.structureRevision`；
  - `after.sections == before.sections`（深比较）；工作经历条目仍含「负责服务开发与稳定性建设」。

### 2. [ticket02 第5条] 新解析失败或导入替换失败时保留旧简历和旧记录 —— **PASS**

证据（`test_acceptance_resume_durability.py`，5 项全过）：

- 空内容被拒：`PUT /api/resume/current`（`raw_text="   \n  "`）→ 422 `简历内容不能为空`；
  再 `GET` → `rawText` 仍为原文、`rawRevision` 不变、`parseStatus=parsed`。
- 导入替换失败保留旧数据：
  - `PUT /api/resume/current/replace`（空内容）→ 422；
  - `PUT /replace`（`raw_revision` 过期）→ 409 `简历内容已变化…`；
  - 两次失败后 `GET`：`rawText==RAW_V1`、`rawRevision/structureRevision` 均与失败前一致。
- 重解析预览版本冲突：`PUT /source` 修改原文后，用旧版本 `POST /parse-preview` → 409；
  旧结构化内容仍在（`isStale=true`，工作经历条目保留旧文本）。
- 结构版本并发冲突：用过期 `structure_revision` `PUT /structured` → 409；
  旧结构化内容未被覆盖（无「已被并发修改」字样，`structureRevision` 不变）。
- 旧记录保留：种入 1 条优化记录后执行失败的 `PUT /replace`（422）→
  `GET /api/optimization-records` 仍返回 1 条，`output == "旧优化结果"`。

### 3. [ticket04 第7条] 只有完成信号/内容完整/输入版本可关联才保存；失败、取消、超时清除部分输出 —— **PASS**

证据（`test_acceptance_task_lifecycle.py`，mock 驱动单条优化全生命周期）：

| 场景 | mock 模式 | 断言结果（关键证据） |
|---|---|---|
| 正常完成 | ok | `succeeded`；DB `output_text==OPTIMIZATION_OK_CONTENT`；`optimization-records` 恰 1 条，`raw_revision==创建时 rawRevision`（输入版本可关联）、`task_id` 一致；mock 收到 1 次请求且 body 含服务端快照「负责服务开发」 |
| HTTP 500 | http500 | `failed`，`error_category=模型服务错误`；`output/record` 均 None；`record_json=None`；记录数 0；`terminal_at` 已写入 |
| 截断响应 | truncated | `failed`，`error_category=模型服务未返回完整结果`；`output_text=None`；记录数 0 |
| 慢响应（无 SSE） | slow(36s) | 约 31s 后 `failed`（**httpx 30s 读超时路径**，明确不是 `timeout` 状态）；`output_text=None`；记录数 0 |
| 取消 | slow(3s) | 启动 0.4s 后 `cancel` → `cancelled`；3.5s 迟到响应被丢弃：状态仍 `cancelled`、`error_category=用户已取消`、`output_text=None`、记录数 0、`terminal_at` 已写入 |
| SSE 断线恢复 | slow(2s) | 首连读帧后断开 → `GET` 可恢复状态 → 重连读到 `succeeded` 终态；**mock `request_count==1`（不重复创建模型请求）**；记录恰 1 条 |
| 配置竞态 | ok + start 前 PUT 改 model_name | `failed`，`error_category=模型配置已变更，请重新发起任务`；`output_text=None`；记录数 0 |

### 4. [ticket05 第5条] 润色任务机制：断线恢复、取消、失败清除、配置竞态、重试；完整成功才保存 —— **PASS**

证据（同文件，polish 走 `POST /api/resume-polish-tasks` + optimization-tasks 端点族）：

- 成功保存：`succeeded`；记录 1 条 `type=full_resume_polish`、`output` 完整、`raw_revision` 关联。
- 断线恢复：首帧后断开 → 重连读到 `succeeded`；mock `request_count==1`；记录恰 1 条。
- 取消：`cancel` → `cancelled`；迟到响应后仍 `cancelled`、`output_text=None`、`terminal_at` 有值、记录数 0。
- 失败清除 + 重试：truncated → `failed` 且 `output_text=None`、`record_json=None`、记录数 0 →
  `POST /api/optimization-tasks/{id}/retry` 200（`retried_from`、`input_snapshot` 与原任务一致）→
  start → `succeeded`，记录恰 1 条（只有完整成功才保存）。
- 配置竞态：start 前 PUT 改配置 → `failed`（`模型配置已变更，请重新发起任务`）、记录数 0、`output_text=None`。

### 5. [ticket06 第6条] 诊断任务机制：流式、断线恢复、取消、失败清除、配置竞态、重试；完整成功保存独立诊断记录 —— **FAIL（1 项产品缺陷，其余子项均 PASS）**

通过的子项证据（同文件）：

- 流式 + 成功保存：SSE 帧可见 running 带增量 `output` → 终态 `succeeded`；
  DB `output_text=None`（成功清空）、`record_json` 有值；`diagnosis-records` 恰 1 条，
  `diagnosis.dimensions` 三键齐全、`overall_score==80.0`（算术平均）、`raw_revision` 关联；
  mock 请求体含结构化快照「星河科技」。
- 流式断线恢复：重连前观察到 `running`+部分输出 → 重连读到 `succeeded`；
  **mock `request_count==1`**；诊断记录恰 1 条。
- 取消清部分输出：running 且 `output_text` 非空时 `cancel` → `cancelled`；
  1.2s 后仍 `cancelled`、`output_text=None`、`record_json=None`、`terminal_at` 有值、记录数 0。
- 失败清除：无 `[DONE]` 截断 → `failed`、`output_text=None`、`record_json=None`、记录数 0；
  HTTP 500 → `failed`、记录数 0、输出清空。
- 配置竞态（请求发出前）：start 前 PUT 改配置 → `cancelled`，
  `error_category` 含「配置在请求发出前已变更」；**mock `request_count==0`（未向模型发出请求）**；记录数 0。
- 重试：HTTP 500 → `failed` → `POST /api/diagnosis-tasks/{id}/retry` 200
  （`retried_from/input_snapshot/config_revision` 断言通过）→ start → `succeeded`；
  原任务保持 `failed`；诊断记录恰 1 条且 `task_id` 指向新任务。
  非 failed 状态重试 → 409（契约边界）。
- SSE 超时路径（约 31s）：mock 挂起流（每 5s 一个 chunk，读超时不触发）+
  SSE 客户端在线 → 120×0.25s 后终态事件 `status=timeout`、`error_category=生成任务超时`；
  DB `status=timeout`、`output_text=None`、`record_json=None`、`terminal_at` 有值、记录数 0。
  与第 3 项「httpx 30s → failed」路径相互区分，两条超时路径均已实测。

**DEFECT-1（导致本项 FAIL）**：`test_diagnosis_save_time_config_race_fails_and_clears_partial_output`

- 复现：诊断流式进行中（已写入部分输出）修改模型配置（`config_revision+1`）→
  保存结果前竞态检查触发 → 任务正确进入 `failed`、`record_json=None`、不保存诊断记录，
  **但 `output_text` 残留 596 字符的完整诊断 JSON，未按「失败清除部分输出」清空**。
- 对照：同一 `run_diagnosis_task` 的其它失败分支（HTTP/格式错误、简历版本变化）均清空
  `output_text`（main.py 对应分支），仅「配置 revision 变化」分支（约 1152-1155 行）漏清。
- 影响：与 ticket06 第6条「失败清除部分输出」不符；残留内容保留至任务 7 日清理。
- 性质：产品缺陷（`backend/app/main.py`），按铁律不修改产品代码，留待修复阶段。

### 6. [ticket04 第10条] 失败/取消/超时任务快照最多保留 7 天、可提前删除 —— **PASS**

证据（`test_acceptance_retention.py`，4 项全过）：

- `OFFRESUME_RETENTION_DAYS=7` 触发 `purge_expired_tasks()`（SQL 级断言）：
  插入 `expired-failed(8天前)/fresh-failed(1天前)/expired-cancelled(30天)/expired-timeout(9天)/
  expired-succeeded(30天)/running` → 删除 3 行，剩余
  `{fresh-failed, expired-succeeded, running}` —— **过期清、未过期留、succeeded 不清、进行中不清**。
- 真实终态链路：`cancel` 端点产生 `cancelled` 行（`terminal_at` 非空）→
  `OFFRESUME_RETENTION_DAYS=0` → purge 删除 1 行，该行从表中消失。
- 提前删除：真实 failed 任务 `DELETE /api/generation-tasks/{id}` → 200 `{"deleted":true}` →
  `GET` 该任务 404；重复 DELETE 404；`running` 任务 DELETE → 409「只能删除已进入终态的任务」。
- 成功记录独立：真实成功优化任务在 `RETENTION_DAYS=0` 下 purge 删除数为 0；
  随后提前 `DELETE` 其生成任务行，`optimization-records` 仍保留原记录，
  当前简历 `rawText/rawRevision` 未被覆盖。

### 7. [ticket04 第9条] 失败任务重试端到端契约 —— **PASS**

证据：

- 新端到端用例 `test_optimization_failure_then_retry_succeeds_e2e`：
  HTTP 500 → `failed` → mock 切回正常 → `POST /api/optimization-tasks/{id}/retry` 200，
  返回 `task_id`（新）、`status=created`、`retried_from`（原 id）、`input_snapshot`（与原任务逐字节一致）、
  `service`（当前 mock base_url）、`config_revision`（当前配置修订）→ start → `succeeded`；
  原任务保持 `failed`；记录恰 1 条且 `task_id` 指向重试任务。
- 既有 `test_optimization_retry.py`（7 项）同轮全绿：重试复制快照、润色任务可重试、
  非 failed 409、异类型/不存在 404、无选中配置 409、无 API Key 409、外发确认失效 409。
- 诊断侧同契约见第 5 项重试证据（`POST /api/diagnosis-tasks/{id}/retry`）。

---

## 缺陷与关切（留给修复阶段）

1. **DEFECT-1（FAIL 项）**：诊断任务「保存结果前配置 revision 变化」失败分支不清
   `output_text`（残留 596 字符），违反 ticket06「失败清除部分输出」。
   位置：`backend/app/main.py` `run_diagnosis_task` 配置竞态保存分支。
2. 诊断 HTTP 500 的 `error_category` 落为「模型返回的诊断结果不完整或格式不可用」，
   而非先抛出的「模型服务错误」——`raise ValueError(category)` 被通用 `except` 覆盖，
   错误类别对用户有误导（不影响终态与记录清除）。
3. 优化/润色缺少「请求发出前配置变更 → 取消任务」检查（diagnosis 已实现）：
   配置在 start 前修改时请求仍会发出（实测 mock `request_count==1`），仅在保存时判 failed。
   不变量「只有完整成功才保存」成立，但与 ticket04 已勾选条目 US71 的措辞不完全一致。
4. SSE 写入 `timeout` 后，若模型流随后结束/出错，`run_*` 异常分支只排除
   `cancelled/succeeded`，会把 `timeout` 覆盖为 `failed`（验收清理阶段观察到；
   用户可见的 SSE 终态帧本身是 timeout）。
5. 超时两条路径已按代码地图 §1.4 实测区分：SSE 在线 → `timeout`；无 SSE 时
   httpx 30s 超时 → `failed`（`模型服务未返回完整结果`）。规格「超时由部署环境配置」
   仍为硬编码 30s，无环境变量出口（既有情况，仅记录）。
6. 优化任务 cancel/timeout 不清 `record_json`（diagnosis 清）——成功前
   `record_json` 本为 None，实际影响面小（既有不对称，仅记录）。

## 结论汇总

| 验收项 | 结果 |
|---|---|
| ticket01 第6条 重启持久化 | PASS |
| ticket02 第5条 解析/替换失败保留旧数据 | PASS |
| ticket04 第7条 优化保存条件与失败/取消/超时清除 | PASS |
| ticket05 第5条 润色任务机制 | PASS |
| ticket06 第6条 诊断任务机制 | **FAIL（DEFECT-1：保存时配置竞态失败未清部分输出；其余子项 PASS）** |
| ticket04 第10条 7 天保留与提前删除 | PASS |
| ticket04 第9条 重试端到端契约 | PASS |

测试命令：`.venv/Scripts/python.exe -m pytest -q` → `1 failed, 48 passed`（49 项）；
`.venv/Scripts/python.exe -m ruff check backend/` → 全绿；uvicorn 子进程已全部清理。
