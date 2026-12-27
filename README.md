# OffResume（离简AI）

MVP 开发环境：MySQL 8.0 通过 Docker Compose 运行，前端与 FastAPI 在宿主机运行。应用不提供账户；同一实例的数据由所有可访问者共享。请仅在你控制的私有网络或已配置外部访问控制的环境开放服务。模型请求会直接发送至使用者配置的模型服务；本项目不接收或中转请求。

## 启动 MySQL

```sh
docker compose up -d mysql
```

Compose 默认仅将 MySQL 绑定到回环地址 `127.0.0.1:3306`，并使用命名卷保留数据库数据。可通过环境变量覆盖数据库名、用户名、密码和宿主机端口。生产或多人可访问环境中请务必设置强密码与访问控制。

## 准备本地加密密钥

API Key 使用 Fernet 对称加密后保存在 MySQL；加密密钥不存入数据库或数据库备份。首次运行前生成并单独保存在部署环境中：

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

将生成的密钥安全地保存为部署环境变量 `OFFRESUME_ENCRYPTION_KEY`，并把它纳入用户控制的部署恢复材料，但不要放进数据库备份或提交到代码库。恢复数据库时先恢复此变量，再启动应用；密钥丢失后，已保存的 API Key 无法解密，需要重新配置。

## 启动 FastAPI

```sh
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r backend/requirements.txt
# PowerShell: $env:OFFRESUME_ENCRYPTION_KEY = '<之前生成并安全保存的密钥>'
# macOS/Linux: export OFFRESUME_ENCRYPTION_KEY='<之前生成并安全保存的密钥>'
uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

`DATABASE_URL` 可覆盖默认的本机 MySQL 连接地址。FastAPI 默认只监听回环地址。

## 启动 Vue 前端

```sh
npm ci
npm run dev
```

Vite 在 `127.0.0.1:5173` 提供前端，并将 `/api` 请求代理到 `127.0.0.1:8000`。首次录入的规则解析完全在本地执行，不调用模型服务。

## 检查

```sh
npm run lint        # ESLint 前端代码
npm run build       # TypeScript 检查 + Vite 生产构建
npm run test:e2e:isolated  # Playwright 真后端全套（自动起隔离后端/库，本地首选）
npm run test:e2e:mock  # Playwright 浏览器测试 + Mock API（无需 Python/Docker）
pytest -q            # 后端 API/验收测试（需要 MySQL；见 backend/tests/）
.venv/Scripts/python.exe scripts/live-smoke.py  # 真实模型手动冒烟（需已配置模型；见 scripts/live-smoke.py）
```

⚠️ **`npm run test:e2e`（不带 isolated）会把 `/api` 代理到 `127.0.0.1:8000` 开发库**，其中 `delete-and-clear` 用例会执行清空全部数据（**包括模型配置与 API Key**）。本地跑真后端 E2E 一律用 `npm run test:e2e:isolated`（自动使用8002 + `offresume_e2e` 隔离库并停掉可能指向开发库的 vite）。CI 使用自己的临时数据库，不受影响。

仓库启用了本地 pre-push 快速检查（ruff + compileall + eslint + vue-tsc，约15秒、无需数据库；`git config core.hooksPath .githooks` 已在本机配置，新克隆需执行一次）。完整 pytest 由 CI 承担。

浏览器 E2E 以 Playwright 打开完整页面，并通过 OpenAI 兼容服务测试边界的同类方式观察浏览器可见行为；数据库持久化验收需在安装了 Docker 与 Python 的环境中启动 MySQL/FastAPI 后进行。`test:e2e:mock` 使用 Node.js Mock API 服务器模拟后端接口，可在无 Python/Docker 环境中验证前端交互逻辑（结构性依赖真实后端的 spec 在 mock 模式下按 `MOCK_API` 守卫跳过）。

## 无 Docker 的便携验收环境（本机替代方案）

本机没有 Docker 时，用便携 ZIP 版 MySQL + 用户级 Python 搭出与 Compose 等价的验收环境（曾用于完成 offresume-mvp 全部票据的真实环境验收）。目录约定（`transfork/.local/offresume-env/`，工作区内、以 `.local/` 整体 gitignore 不入库；2026-12-24 由仓库同级目录迁入）：

```
.local/offresume-env/
├── mysql/mysql-8.0.42-winx64/   # MySQL ZIP 解压（无 unzip 时用 python -m zipfile -e）
├── mysql-data/                  # mysqld --initialize-insecure 生成的数据目录
├── enc.key                      # OFFRESUME_ENCRYPTION_KEY（Fernet 密钥，不入库）
└── put-resume.json 等           # 验收时的请求体临时文件
```

```sh
# 1. 启动 MySQL（等价 docker compose up -d mysql；端口 3306，凭据同 compose 默认值）
mysql/mysql-8.0.42-winx64/bin/mysqld.exe --no-defaults \
  --basedir=<abs>/mysql/mysql-8.0.42-winx64 --datadir=<abs>/mysql-data \
  --port=3306 --bind-address=127.0.0.1 --console

# 2. 建库建用户（root 初始无密码）
mysql.exe -u root -e "CREATE DATABASE offresume; CREATE USER 'offresume'@'%' IDENTIFIED BY 'offresume'; GRANT ALL ON offresume.* TO 'offresume'@'%';"

# 3. venv + 依赖（Python 3.12；WindowsApps 里的 python 是商店假桩，用绝对路径）
python -m venv .venv && .venv/Scripts/python.exe -m pip install -r backend/requirements.txt -r backend/requirements-dev.txt

# 4. 启动后端（密钥从 enc.key 读）
export OFFRESUME_ENCRYPTION_KEY=$(cat .local/offresume-env/enc.key)
.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

约定：pytest 默认库 `offresume_test_a`（并行套件用 `_b`），验收子进程用 `offresume_acc`，E2E 用 `offresume_e2e`；**建新库/授权一律用 root**（`offresume` 用户无 GRANT/CREATE DATABASE 权限，实测 ERROR 1044）；端口 8001 留给重启持久化测试、8002 给验收 E2E、18080 给 mock。**重装依赖/改 requirements 前先停 dev 后端（8000）**——运行中的 uvicorn 会锁住 .pyd 文件导致 pip 报 WinError5。Windows 怪癖：GBK 控制台跑 pip/pytest 前设 `PYTHONIOENCODING=utf-8` 可消编码报错；Git Bash 的 `/tmp` 路径 Windows Python 看不见。验收报告与代码地图存放在仓库内 `docs/archive/offresume-impl-notes/`（exploration.md、acceptance-api.md、acceptance-e2e.md；2026-12-24 由仓库同级目录迁入，2026-12-27 随仓库瘦身归档迁入）。
