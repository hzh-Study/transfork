# 写后快速检查（post-action）

> 目标：改动落盘后 1 分钟内发现「破坏已确认约束」或「需求工件脱节」。
> 不是完整测试；完整证据仍以 verify-report 与 CI 为准。

## 自动/半自动

1. 运行 `python docs/harness/linters/invariant-check.py` — 缺 ADR/索引等硬锚点则 FAIL。
2. 运行 `python docs/harness/linters/spec-sync-check.py` — active 需求 spec/tasks/verify 警告。
3. 改了 `backend/` → `ruff check backend/` + `ruff format --check backend/`。
4. 改了 `frontend/src` 或 `e2e` → `npm run lint`；涉构建再 `npm run build`。
5. 改了术语/用户可见文案 → `python scripts/check-glossary-avoid.py`。

## 一致性提醒（人工扫一眼）

- [ ] 是否触碰 `docs/harness/invariants/biz.md` 已确认五条？触碰则先改 ADR/规约再改码。
- [ ] 新敏感列是否走 ADR-0003 加密？新公开路由是否误加进锁外？
- [ ] 当前活跃 feature 的 `tasks.md` 是否勾选了刚完成的项？finding 是否关闭或记入 verify-report？
- [ ] 知识事实是否变了（表/接口/边界）？变了则标出需回写 knowledge 的文件，不在 harness 里堆现状描述。
- [ ] 改了 `.vue`/store/`domain/*-api`？对照 `invariants/component.md` / `state.md` / `api.md` 与 `docs/knowledge/{components,state,api-endpoints}.md` 是否需回写。
- [ ] 改了共享组件或 API 封装？引用方与 e2e/mock 是否仍成立。

## 禁止

- 用 post-action 绿代替 pytest/e2e。
- 为消除警告而删除或放宽已确认约束条目。
