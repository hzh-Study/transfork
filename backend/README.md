# 后端

FastAPI API 服务。入口：`uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000`。配置 `DATABASE_URL` 可更换 MySQL 连接地址。当前简历原文与本地规则解析结果存于 MySQL 的 `current_resume` 表；API 不调用模型服务。