# 01: 录入并本地保存一份结构化简历

**What to build:** 用户无需注册，通过粘贴纯文本或导入 Markdown 建立一份当前简历；系统在用户控制的环境中解析、保存并展示标准模块、顺序和未识别内容。包括可启动的基础应用和本地数据库运行路径。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [x] 用户可以粘贴纯文本或导入 Markdown 文件建立当前简历；允许非空但不完整的简历，拒绝空内容。
- [x] 首次录入后自动在用户控制的环境内解析，不调用模型服务。
- [x] 结构化简历展示个人基础信息、教育经历、工作经历、项目经历、技能清单、自我评价等标准模块，并拆分工作和项目经历条目。
- [x] 保留原始简历文本、模块及条目出现顺序、未识别内容；未识别内容独立展示，不可直接编辑或归类。
- [x] 解析成功后，用户可查看当前结构化简历；解析失败时原始简历文本仍被保存，提供明确失败状态和重试路径。
- [x] 提供可启动的应用与本地持久化路径；服务重启后已保存简历仍可查看。（2026-12-20 真实验收通过：本机从零搭建 Python 3.12.10 + 便携 MySQL 8.0.42 + uvicorn，重启持久化由 `backend/tests/test_acceptance_restart_persistence.py` 覆盖——创建简历→终止进程→重启→简历与 sections/rawRevision 逐字段一致。）

## Comments

- 2026-12-20 环境验收完成（integration/offresume-mvp）。过程中发现并修复两个环境阻塞缺陷（commit 81d8e4e）：①`require_usable_resume` 缺 `async`，HEAD 上后端模块无法导入（CI 的 `ast.parse` 检查测不出 await 上下文错误）；②PyMySQL 1.2.x 将 `ping(reconnect)` 默认值改为 False，与 SQLAlchemy 2.0.40 + aiomysql 的 pool_pre_ping 不兼容，钉住 `pymysql==1.1.3`。Docker Compose 路径未变，本机验收使用同版本 MySQL 8.0 直连。
