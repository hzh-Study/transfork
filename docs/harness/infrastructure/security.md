# 安全规范

> 技术栈：Fernet 信封加密（cryptography 51.0.1）+ 实例锁中间件 + 日志脱敏（log_scrub）+ 无账号体系
> 更新时间：2026-12-27
> 规范性来源：ADR-0001、ADR-0003、service-boundary、GLOSSARY

## 敏感字段加密

| 字段/类别 | 保护方式 | 组件与配置位置 | 适用范围 |
|-----------|----------|----------------|----------|
| 业务正文列（简历原文/结构、快照、记录 JSON、导入文件等） | DEK Fernet 字段加密，前缀 `ENC1$` | `backend/app/data_crypto`（ADR-0003） | 落库正文 |
| `model_configs.api_key_ciphertext` | 部署密钥 `OFFRESUME_ENCRYPTION_KEY` 封装 | 与字段 DEK 分层 | API Key |
| 实例密码 | salt + hash；KEK 封装 DEK | `instance_lock` | 实例门禁 |
| 直接身份信息 | 默认不外发；按次放行 | identity 过滤链路 | 模型请求 |

- **硬约束**：密钥只经环境变量注入，不写入源码/示例/日志；进程内 DEK 在锁定/销毁/重启时清空（ADR-0003）。
- 禁止用 MD5/Base64 冒充加密；禁止把 API Key 与业务 DEK 合成一层。

## 日志脱敏

- LogRecord 工厂统一脱敏：密文、密钥形态串、URL 查询串（ADR-0003；`app/log_scrub.py`）。
- **硬约束**：日志、错误响应不得包含 API Key、实例密码、DEK/KEK、未脱敏个人信息与简历正文。
- 脱敏覆盖字段别名与嵌套结构；新增敏感字段先扩展 scrub 再上线。

## 配置安全

- 必填/敏感 env：`OFFRESUME_ENCRYPTION_KEY`、`DATABASE_URL`、MySQL compose 口令等；`.env` 已在 `.gitignore`（保留 `!.env.example`）。
- 示例与测试夹具只用占位符；真实凭据不进 git。

## 输入校验

- Pydantic 校验形态；业务边界校验（实例锁、过期结构、外发确认、岗位归属）在服务端执行，不信任前端。
- 文件导入有大小上限（BR-17）；破坏性操作需确认参数匹配（BR-18）。
- SQL 全参数化（见 database.md）。

## 接口鉴权

- **无用户/JWT/RBAC**。唯一门禁：中间件 `instance_access_guard`（ADR-0001）。
- 公开端点（api/index.md）：`GET /api/health`、`GET /api/instance/status`、`POST /api/instance/password|unlock|destroy|lock`。
- 其余 `/api/*`：实例须已初始化且已解锁，否则 409/423；迁移中额外 423。
- **硬约束**：新增业务路由默认受实例锁保护；若标为公开端点，须显式加入 `INSTANCE_PUBLIC_ENDPOINTS` 并说明理由（评审项）。

## 依赖安全

- 后端直接依赖精确钉版 + lock 同步门禁（`scripts/check-lock-sync.py`、`pip check`）。
- 升级破坏性传递依赖须显式钉住并注释原因（PyMySQL 案例，CODING_STANDARDS 1）。
- 漏洞扫描：`<!-- TODO: 待确认 -->`（未检出专用 Snyk/audit 流水线；npm audit/pip-audit 是否纳入 CI 待产品/工程确认）。

## 验证

- 后端 pytest 覆盖锁/解锁/加密迁移/备份恢复等路径；E2E 覆盖浏览器级门禁。
- 安全相关回归：缺密钥启动失败、锁定 423、迁移窗口拒绝、日志无明文密钥——已有用例见 `backend/tests/`，新增安全路径须补测。
