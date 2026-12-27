# API 调用规约

> 来源：`docs/knowledge/api-endpoints.md` 实际封装层 + 后端 `infrastructure/api.md` 契约 + 模板基线。
> 封装基础：**原生 `fetch`**（无 axios、无全局拦截器）；端点约 **165** 个唯一方法+路径，全部落在 `frontend/src/domain/*-api.ts`。

## 统一封装原则

- **所有** HTTP 调用必须经 `frontend/src/domain/*-api.ts` 导出函数；View/Component/Store **禁止**直接 `fetch('${apiBase}...')`
- 每文件统一：`const apiBase = import.meta.env.VITE_API_BASE_URL ?? "/api"`
- POST/PUT/PATCH 手动 `Content-Type: application/json` + `JSON.stringify`；文件上传用 `FormData`（templates 导入等）
- 新端点：先改后端 → 更新 `docs/knowledge/api/*` 或 `api-endpoints.md` → 再加 `domain/*-api.ts` 函数与类型

## 错误处理规范

### 项目实际模式（保持一致，不强行 axios 化）
- `response.ok` 检查 → 解析 FastAPI `detail` → `throw new Error(中文文案)`
- 结构化错误类（已有）：`BackupApiError`、`InstanceApiError`（含 `retry_after_seconds`）、`TemplateApiError`——破坏性/需分支的错误优先扩展这些模式而非散落字符串匹配
- **无**全局 401 跳转、无全局 toast、无统一业务码信封（与后端单实例、无账号体系一致，见 ADR-0001）

### 错误分层（评审用）
1. **请求层**：网络失败/超时——由调用方提示重试；当前多数无 AbortController（轮询/重试在 store 或 `domain/stall-retry.ts`）
2. **协议层**：非 2xx + `detail` 文案展示
3. **业务层**：依赖后端 HTTP 语义；前端不另造平行错误码表

**禁止**：吞掉错误只 `console.log`；在未读 `docs/knowledge/api-endpoints.md` 时重复定义同路径不同语义的函数。

## 鉴权与外发边界

- **无** Authorization/Bearer 注入（全仓库无 token 头）——不得擅自加 JWT/OAuth 流程而不改 ADR-0001
- 实例锁/密码类走既有 `instance-api`；敏感外发遵守 harness `invariants/biz.md` 隐私门禁与身份字段放行
- **禁止**：默认外发身份信息；密钥进前端仓库或日志

## 缓存与重试

- 写操作（POST/PUT/DELETE）不缓存；读接口由调用方按需刷新（版本切换前 `flushStructuredSave` 等既有语义）
- 重试/防抖：简历保存 250ms 防抖队列在 `stores/resume.ts`；任务类重试见 `domain/stall-retry.ts` 与各 View
- **禁止**：对非幂等 POST 盲目自动重试造成双写

## 超时与取消

- 现状：多数请求无超时/`AbortController`；长任务用后端 task 轮询模型
- 新增长耗时交互时：优先复用任务轮询模式；引入全局超时须改本规约与 api-endpoints 知识

## 端点变更同步清单

1. 后端路由/模型变更
2. `docs/knowledge/api/*.md` + `api-endpoints.md`
3. 对应 `domain/*-api.ts` 类型与函数
4. 相关 store/View 调用方
5. e2e/mock（`frontend/e2e/mock-model.ts` 等）按需更新
