# CR / 评审检查清单

> 评审时对照；机械项以 CI 为准，本清单补「约束与证据」维度。
> 详细判断规则见 `CODING_STANDARDS.md`（评审阶段读）。

## 1. 代码规范

- [ ] Python：`ruff check` / `ruff format --check` 干净；风格与 `backend/app` 邻域一致
- [ ] 前端：`npm run lint` 干净；`vue-tsc` 随 build 通过
- [ ] 用户可见文案与命名符合 `GLOSSARY.md`；Avoid 词条未回潮
- [ ] 直接依赖 `==` 钉版；改依赖已 `regen_lock` + lock 同步
- [ ] 无临时 print/调试残留；无合并「聪明正则拼块」（结构化冲突取一边+重放 delta）
- [ ] 组件命名符合 `invariants/component.md`（PascalCase、`*View.vue` 对齐路由）
- [ ] Props/Emits 契约合规；共享 Dialog（如 SuggestionReviewDialog）变更已评估全部引用方
- [ ] 无新增无注释 `any`（types.md）；API 调用经 `domain/*-api.ts`（api.md）
- [ ] 状态改动符合 `invariants/state.md`；跨 store 新依赖已写入白名单/知识

## 2. Invariants（docs/harness/invariants/biz.md）

- [ ] 未违反 ADR-0001（无擅自加账号/RBAC）
- [ ] 未违反 ADR-0003（加密分层、DEK 生命周期、日志无密钥）
- [ ] 未违反 ADR-0002（过期结构未被编辑/AI/导出路径使用）
- [ ] 外发路径有确认与身份过滤；无新增默认外发

## 3. 架构约束（docs/harness/architecture/index.md）

- [ ] 仍在 FastAPI 单体/约定分层内；拆 main.py 前已改 CLAUDE.md + CODING_STANDARDS
- [ ] 无擅自引入 MQ/RPC/微服务/读写分离/Redis（若有则先改架构文档与 ADR 议题）
- [ ] 数据变更同步：模型+迁移、knowledge/database、conftest.TABLES、测试
- [ ] 技术版本与依赖策略未静默漂移

## 4. Tasks checkpoint

- [ ] 对应 `docs/specs/active/<feature>/tasks.md` 项已更新状态
- [ ] 范围外改动有票/有说明（产品边界 → requirements / spec Out of Scope）
- [ ] 重复三处已抽；唯一事实源未复制（如 TABLES）

## 5. Verification 证据

- [ ] 相关 pytest / backend:quick|core / lint / build 已跑并记录
- [ ] E2E：使用 `test:e2e:isolated` 或 `test:e2e:mock`，未裸跑清库命令
- [ ] `verify-report.md` 已含 Standards 轴与 Spec 轴结论及 finding 处置

## 6. Finding 对账

- [ ] 双轴 finding：已修 / 明确 wontfix+理由 / 移入下轮，无静默丢失
- [ ] 放宽测试断言仅限竞态/导航/文案对齐，并在提交说明对照规格（CODING_STANDARDS 2）
- [ ] 安全/隐私相关 finding 无「先上线后补」除非产品书面确认

## 7. 知识与约束回写

- [ ] 行为变化是否需要更新 knowledge（勿把现状误写成新硬规则）
- [ ] 硬约束变更是否走了 ADR/用户确认并更新 harness
