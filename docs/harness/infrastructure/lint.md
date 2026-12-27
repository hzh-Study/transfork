# 代码质量规范

> 来源：根 `eslint.config.mjs` 实际配置 + `docs/knowledge/build.md` / CLAUDE.md 命令 + 模板基线。
> **未检出 Prettier**（`package.json` 无 prettier 依赖/脚本）→ 格式以 ESLint + 既有邻域风格为准（<!-- TODO: 待确认 --> 是否引入 Prettier）。

## ESLint（flat config，`eslint.config.mjs`）

### 覆盖范围
- `frontend/src` + `frontend/e2e`（`npm run lint`）
- 解析：`typescript-eslint` recommended + `eslint-plugin-vue` flat/recommended
- Vue 文件：`vue-eslint-parser` + TS parser

### 与模板差异的项目实际规则（须遵守）
- `vue/multi-word-component-names`: **off**（项目允许 `App.vue` 等单词名——现状，非放开任意命名）
- `vue/require-default-prop`: **off**
- `@typescript-eslint/no-unused-vars`: warn，`argsIgnorePattern: '^_'`
- **e2e 断言预算**（自定义）：`frontend/e2e/**/*.ts` 中 `timeout:` 后禁止内联字面量，须用命名常量（`scripts/e2e-budgets.json` 契约）
- `no-empty-pattern` 允许 Playwright 夹具 `async ({}, use)` 惯用形

### 门禁用法
- 纯检查：`npm run lint`
- 修复：`npm run lint:fix`
- **禁止**：在 CI/本地用关闭规则的方式“修” lint；要改规则先改 `eslint.config.mjs` 并说明来源

## 格式化

- 无 Prettier 配置时：不引入半套 prettier；保持与邻域文件一致的缩进/引号风格
- 若后续引入 Prettier：须补配置、接入 scripts，并更新本文件与 CI

## Git 提交规范

沿用仓库既有约定（Conventional Commits 风格，见近期提交）：

```
<type>(<scope>): <subject>
```

常见 type：`feat` / `fix` / `docs` / `style` / `refactor` / `perf` / `test` / `chore`。

## 与 CI / 仓库门禁的关系

| 门禁 | 命令 | 范围 |
|------|------|------|
| 前端 Lint | `npm run lint` | src + e2e |
| 类型+构建 | `npm run build` | vue-tsc + vite build |
| 后端 | `ruff check` / `ruff format --check` | `backend/`（不在本文件展开） |
| 词汇表 | `python scripts/check-glossary-avoid.py` | 用户可见文案 Avoid 词条 |
| HelixHarness linters | `docs/harness/linters/*.py` | 约束/需求工件维度（warning 或锚点） |

**禁止**：用 HelixHarness post-action 绿替代 `npm run lint` / `build` / e2e。
