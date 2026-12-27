# 类型系统规范

> 来源：仓库根 `tsconfig.json` 实际配置 + `docs/knowledge/build.md` 扫描 + 模板基线。

## TypeScript 配置（实际）

根 `tsconfig.json` 关键项：

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "strict": true,
    "noEmit": true,
    "isolatedModules": true,
    "jsx": "preserve",
    "lib": ["ES2022", "DOM", "DOM.Iterable"],
    "types": ["vite/client", "node"]
  },
  "include": [
    "frontend/src/**/*.ts",
    "frontend/src/**/*.vue",
    "frontend/e2e/**/*.ts",
    "vite.config.ts",
    "playwright.config.ts"
  ]
}
```

- **`strict: true` 已开启**；类型门禁由 `vue-tsc --noEmit`（`npm run build` / `typecheck`）执行
- 无 `paths` 别名——源码使用相对路径导入（与 `vite.config.ts` 无 `resolve.alias` 一致）
- **禁止**：为过检查而关闭 `strict`、扩大 `include` 外的未检路径，或引入未文档化的 path 别名

## any 使用规范

✅ **允许**：
- 第三方/平台返回的真正未知结构（收窄前的 `unknown` 优先）
- 临时兼容（必须 `TODO: 待确认` 或引用票号）

❌ **禁止**：
- 新代码默认 `: any`；Props / API 返回类型直接 `any`
- 用 `any` 绕过 Element Plus 或 Vue 生命周期类型

**替代**：`unknown` + 类型守卫；接口泛型；`domain/*` 内已有具体响应类型时直接复用。

> linter 提示：`docs/harness/linters/invariant-check.py` 对仓库内 `: any` 计数做软警告（阈值见脚本）。

## 类型定义规范

1. **接口/类型命名**：PascalCase；不强制 `I` 前缀
2. **领域类型位置**：与实现同文件，或 `frontend/src/domain/*.ts` 内共享导出（如 resume、ats、suggestion 类型）
3. **枚举/字面量联合**：与后端契约对齐时以 `docs/knowledge/api-endpoints.md` / 后端 schema 为准
4. **泛型参数**：有意义命名（如 `T` 仅限极短 helper）

## 类型导出

- 跨 `views`/`stores`/`components` 共享的类型优先从 `domain/` 导出
- 组件 Props：`defineProps<{...}>()` / `defineEmits<{...}>()`（`<script setup>`），类型即契约
- **禁止**：在多个文件复制同一响应结构而不抽公共类型（唯一事实源）
