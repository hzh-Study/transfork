# API 接口清单

> 生成时间：2026-12-27
> 信息来源：代码扫描（准确性依赖注解完整性；FastAPI 应用全部路由集中于 `backend/app/main.py`，无 OpenAPI 规范文件）
> 接口总数：177 个（HTTP: 177 个，Thrift: 0 个，gRPC: 0 个，Dubbo: 0 个）

## 模块索引

| 序号 | 模块 | 协议 | 接口数 | 详情文件 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | 实例安全（密码/锁定/销毁/健康检查） | HTTP REST | 9 | [instance-api.md](./instance-api.md) |
| 2 | 模型配置 | HTTP REST | 8 | [model-config-api.md](./model-config-api.md) |
| 3 | 简历版本与源文件 | HTTP REST | 14 | [resume-version-api.md](./resume-version-api.md) |
| 4 | 当前简历与修改历史 | HTTP REST | 12 | [resume-current-api.md](./resume-current-api.md) |
| 5 | 岗位目标 | HTTP REST | 5 | [job-target-api.md](./job-target-api.md) |
| 6 | 简历诊断 | HTTP REST | 10 | [diagnosis-api.md](./diagnosis-api.md) |
| 7 | 优化（润色/单条/定向/结果总览） | HTTP REST | 23 | [optimization-api.md](./optimization-api.md) |
| 8 | 岗位匹配 | HTTP REST | 9 | [matching-api.md](./matching-api.md) |
| 9 | 求职文档 | HTTP REST | 15 | [job-document-api.md](./job-document-api.md) |
| 10 | 身份资料字段 | HTTP REST | 5 | [identity-api.md](./identity-api.md) |
| 11 | 备份与恢复 | HTTP REST | 4 | [backup-api.md](./backup-api.md) |
| 12 | 职业档案 | HTTP REST | 20 | [career-profile-api.md](./career-profile-api.md) |
| 13 | 优化建议处理 | HTTP REST | 2 | [suggestion-api.md](./suggestion-api.md) |
| 14 | ATS 检测 | HTTP REST | 7 | [ats-api.md](./ats-api.md) |
| 15 | 自定义模板 | HTTP REST | 10 | [template-api.md](./template-api.md) |
| 16 | 风险检测 | HTTP REST | 5 | [risk-api.md](./risk-api.md) |
| 17 | 面试准备 | HTTP REST | 19 | [interview-api.md](./interview-api.md) |

---

## 通用约定

### 应用结构

- 单 FastAPI 应用（`backend/app/main.py`，`app = FastAPI(title="OffResume API")`），全部路由为 `@app.get/post/put/delete/patch`，无 APIRouter 拆分、无 `/v1`/`/v2` 版本前缀。
- 基础路径均为 `/api/...`；所有接口均为本地单用户语义，**无用户登录/JWT/Session 鉴权**。

### 鉴权（实例锁）

- 中间件 `instance_access_guard` 作用于所有 `/api/*` 请求：实例设置过密码后，除下列公开端点外，**所有接口都要求实例处于已初始化且已解锁状态**，否则返回 423（锁定）/409（未初始化）/423（存量加密迁移中）。
- 公开端点（`INSTANCE_PUBLIC_ENDPOINTS`）：
  - `GET /api/health`
  - `GET /api/instance/status`
  - `POST /api/instance/password`
  - `POST /api/instance/unlock`
  - `POST /api/instance/destroy`
  - `POST /api/instance/lock`
- 各模块详情表中「需要鉴权」列统一标注为「实例解锁」（公开端点标「否」）；后文不再逐接口重复解释。

### 响应包装

- **无统一 `Result<T>`/`ApiResponse<T>` 包装**：成功响应即业务 JSON 对象（如 `{"version": {...}}`、`{"records": [...]}`），字段在各接口「响应」节直接展开。
- 错误响应两类：
  - FastAPI `HTTPException` → `{"detail": "<中文提示>"}`，状态码 400/401/404/409/422/429/503 等；
  - 业务 `JSONResponse` → `{"error": "<错误码>", "message": "<中文提示>"}`（部分附 `retry_after_seconds`、`existing_id`、`diff` 等扩展字段）。

### 任务族通用模式

- AI 任务统一为：`POST .../tasks` 创建（返回 `task_id`，`status="created"`）→ `GET .../events` SSE 轮询进度 → `POST .../start` 启动 → `POST .../cancel` 取消 → `POST .../retry` 重试失败任务。
- SSE（`text/event-stream`）事件：`event: status` + `data: {"task_id","status","output","error_category"}`，每 0.25s 轮询，终态（succeeded/failed/cancelled/timeout）后结束；任务不存在时 `event: error`；超时兜底 `{"status":"timeout","error_category":"生成任务超时"}`。
- 任务状态枚举：`created` / `running` / `succeeded` / `failed` / `cancelled` / `timeout` / `result_deleted`。
- 共享重试响应（`_retry_failed_task`）：`{"task_id", "status":"created", "retried_from", "input_snapshot", "service", "config_revision"}`；求职文档与面试族额外附 `params`、`preview`（`task_preview_view`，见下）。
- `service`（字符串形式，诊断/优化/匹配族）为模型服务 Base URL；`service`（对象形式，求职文档/面试族，`model_service_view`）字段：`config_id`、`name`、`base_url`、`model_name`、`config_revision`。
- `task_preview_view` 字段：`final_text`、`service`（对象）、`identity`（`{released:[id], filtered:[id], fields:[{id,kind,label,released,filtered}]}`）、`params`、`template`、`fact_constraints`（固定 4 条事实约束文案数组）。

### 关键枚举

| 枚举 | 取值 |
| :--- | :--- |
| 岗位类别 job_category | 前端开发、后端开发、产品经理、运营、设计、市场、人事行政、通用 |
| 优化强度 strength | 轻度、中度、深度（默认中度） |
| 档案条目类型 entry_type | work_experience、project_experience、skill、certificate、award、education |
| 档案条目状态 status | draft（草稿）、pending（待确认）、verified（已核实） |
| 身份字段类别 kind | name、phone、email、address、other |
| 求职文档类型 doc_type | cover_letter（求职信）、application_email（投递邮件）、hr_message（HR 沟通话术）、self_intro（自我介绍） |
| 自我介绍时长 intro_duration | 1min、3min |
| 风险处理状态 | 已核实、计划修改、忽略（null=清除） |
| 面试记录状态 | generating（生成中）、organizing（待整理）、ready（已准备） |
| 面试问题类别 | resume_followup（简历经历追问）、behavioral（行为面试）、professional（岗位专业问题）、general（通用问题） |
| 建议/整改处理状态 | pending、accepted、rejected、edited |
| 标记处理状态 marker | pending、confirmed |
| 优化操作类型 operation_type | entry_optimization（单条经历优化）、full_resume_polish（全文润色）、targeted_optimization（岗位定向优化） |

### 备注

- AI 生成的内嵌结果（诊断 JSON、匹配 JSON、优化 output、ATS analysis、风险 results 等）的深层结构由模型输出契约决定，各接口按 `object` 记录并注明内容来源，字段详见对应记录序列化说明。
- 字段说明无法从代码确定处标注 `<!-- TODO: 待确认 -->`。
