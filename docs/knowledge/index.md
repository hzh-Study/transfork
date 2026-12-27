# 知识库索引

> 唯一入口。按「文件/目录 | 定位 | 加载时机」选择叶子加载；不要整库读入。

| 文件/目录 | 定位 | 加载时机 |
|-----------|------|----------|
| [project-context.md](project-context.md) | 项目上下文：project-mode、技术栈、架构风格、业务域、评审导向 | propose/apply 必读 |
| [architecture.md](architecture.md) | 后端+前端技术栈全景、架构设计、工程规范、环境端口 | 涉及技术选型、依赖、CI、端口、架构分层时 |
| [domain-model.md](domain-model.md) | 能力地图：业务场景、模块、领域对象、状态机、BR 规则 | 涉及业务规则、状态机、实体归属时 |
| [service-boundary.md](service-boundary.md) | 服务核心定位、核心职责、显性边界（极简一页） | 涉及服务边界、立项判断、架构评审时 |
| [service-meta.yaml](service-meta.yaml) | 结构化服务元数据：role、上下游、owned_data、事件、能力 | 涉及服务角色、数据归属、事件流查询时 |
| [domain-mapping.md](domain-mapping.md) | 产品别名→业务域目录映射（手动维护） | 涉及领域命名对齐、产品文档别名解析时 |
| [database/index.md](database/index.md) | 26 张表清单、字段详情、索引、持久化证据 | 涉及表结构、字段、索引、ORM 映射时 |
| [database/er.md](database/er.md) | ER 关系图 | 涉及表关系、级联、外键语义时 |
| [api/index.md](api/index.md) | 177 个 HTTP 接口总索引与通用约定（鉴权/响应/任务族） | 涉及接口清单、路由归属、通用协议时 |
| [api/instance-api.md](api/instance-api.md) | 实例安全接口（密码/锁定/销毁/健康） | 涉及实例锁、解锁、销毁接口时 |
| [api/model-config-api.md](api/model-config-api.md) | 模型配置接口 | 涉及模型配置、连通性、外发确认接口时 |
| [api/resume-version-api.md](api/resume-version-api.md) | 简历版本与源文件接口 | 涉及简历版本 CRUD、源文件接口时 |
| [api/resume-current-api.md](api/resume-current-api.md) | 当前简历与修改历史接口 | 涉及结构化编辑、历史回退接口时 |
| [api/job-target-api.md](api/job-target-api.md) | 岗位目标接口 | 涉及岗位目标接口时 |
| [api/diagnosis-api.md](api/diagnosis-api.md) | 简历诊断接口 | 涉及诊断任务接口时 |
| [api/optimization-api.md](api/optimization-api.md) | 优化（润色/单条/定向/结果总览）接口 | 涉及优化任务与结果接口时 |
| [api/matching-api.md](api/matching-api.md) | 岗位匹配接口 | 涉及匹配分析接口时 |
| [api/job-document-api.md](api/job-document-api.md) | 求职文档接口 | 涉及求职文档生成/编辑接口时 |
| [api/identity-api.md](api/identity-api.md) | 身份资料字段接口 | 涉及身份资料、过滤放行接口时 |
| [api/backup-api.md](api/backup-api.md) | 备份与恢复接口 | 涉及备份、恢复接口时 |
| [api/career-profile-api.md](api/career-profile-api.md) | 职业档案接口 | 涉及档案条目、提取候选接口时 |
| [api/suggestion-api.md](api/suggestion-api.md) | 优化建议处理接口 | 涉及建议接受/拒绝/编辑接口时 |
| [api/ats-api.md](api/ats-api.md) | ATS 检测接口 | 涉及 ATS 检测与整改接口时 |
| [api/template-api.md](api/template-api.md) | 自定义模板接口 | 涉及模板 CRUD/导入导出接口时 |
| [api/risk-api.md](api/risk-api.md) | 风险检测接口 | 涉及风险检测与问题处理接口时 |
| [api/interview-api.md](api/interview-api.md) | 面试准备接口 | 涉及面试准备生成/编辑/导出接口时 |
| [build.md](build.md) | 前端构建配置与脚本扫描 | 涉及 Vite/npm scripts/构建产物时 |
| [structure.md](structure.md) | 前端目录结构扫描 | 涉及前端目录布局、模块位置时 |
| [style.md](style.md) | 前端样式与设计令牌扫描 | 涉及样式、断点、主题时 |
| [api-endpoints.md](api-endpoints.md) | 前端 API 封装层端点清单 | 涉及前端 domain/*-api 调用封装时 |
| [routes.md](routes.md) | 前端路由配置扫描 | 涉及页面路由、导航时 |
| [state.md](state.md) | 前端 Pinia 状态扫描 | 涉及 store、跨页面状态时 |
| [components.md](components.md) | 前端高价值组件 Props/Emits/State | 涉及组件复用、props 契约时 |
| [prd/](prd/) | 用户提供的原始需求资料归档 | 用户放入 PRD 或历史需求时 |
| [exp/](exp/) | 可复经验沉淀 | Apply/Archive 按确认写入经验时 |
