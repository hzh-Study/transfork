# API 接口设计规范

> 技术栈：FastAPI 0.115.12 + Pydantic（无独立 APIRouter 拆分，无 /v1 前缀）
> 更新时间：2026-12-27
> 事实来源：`docs/knowledge/api/index.md` 及各模块叶子

## 统一响应格式

- **无统一 Result/ApiResponse 包装**：成功响应即业务 JSON 对象（如 `{"version": {...}}`、`{"records": [...]}`）。
- 错误两类：
  - FastAPI `HTTPException` → `{"detail": "<中文提示>"}`（400/401/404/409/422/429/503 等）；
  - 业务 `JSONResponse` → `{"error": "<错误码>", "message": "<中文提示>"}`（可附 `retry_after_seconds`、`existing_id`、`diff` 等）。
- **硬约束（协议兼容）**：不得为套用模板新增统一包装类或改已有字段名/成功语义；新接口沿用上述两类错误形态。

## 错误码规范

- 业务错误码以 `error` 字符串字段表达（中文 `message`），定义散落在 `backend/app/main.py` 各处理器；无独立错误码枚举文件。
- HTTP 状态与业务拒绝对齐现状：锁/未初始化/迁移中 → 423/409；冲突/过期 → 409；校验 → 422。
- 新增错误：同一路径复用既有 `error` 风格与状态码，避免魔法值；具体枚举清单见 api 叶子文档。
- `<!-- TODO: 待确认 -->` 是否需要收敛为集中错误码表（当前无既定规则）。

## 入参校验

- Pydantic 模型在路由签名中声明；FastAPI 自动校验，失败由默认/自定义 handler 转为 422 或业务 JSONResponse。
- 业务规则校验（过期结构、实例锁、外发确认等）在路由/领域层显式抛 `HTTPException`，不依赖前端隐藏。

## 幂等性

- **当前无 Redis/分布式幂等组件**（无缓存中间件）。
- 任务族以「创建快照 + 状态机」约束重复启动/重试（仅失败可重试，见 knowledge BR-07）；破坏性操作需显式确认参数匹配（BR-18）。
- `<!-- TODO: 待确认 -->` 若未来需要写幂等键，方案须单独确认（DB 唯一约束 vs 应用层），不得默认引入 Redis。

## 接口文档

- `FastAPI(title="OffResume API")` 自动 OpenAPI；**无独立 Swagger 注解体系**（非 Spring）。
- 新路由保持集中在 `main.py` 与既有路径风格 `/api/...`。

## HTTP 客户端规范

- 对外模型调用使用 `httpx`（同步/异步）；**必须设置超时**（受 `OFFRESUME_TASK_TIMEOUT_SECONDS` 等配置约束），禁止无超时默认。
- 连通性探测只发最小请求，不保存响应正文（GLOSSARY「连通性测试」）。

## 版本管理

- 当前 **URL 无 `/v1` 版本前缀**；演进靠字段新增与兼容迁移（见 database.md / main.py 迁移）。
- 已上线接口不直接删除/改义入参字段；废弃字段先兼容读再议删除。
- 引入 URL 版本策略属架构变更，须先改本文件与 architecture/index.md。

## 分页规范

- 列表接口分页参数与响应形状以 `docs/knowledge/api/*.md` 为准；无 PageHelper（非 Java 栈）。
- 默认页大小上限遵循各接口已实现 cap；新接口 ≤ 既有最大常见页大小，避免无界查询。
