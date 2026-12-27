# 前端样式方案

> 生成时间：2026-12-27
> 扫描角色：init_scan_frontend-meta（子任务 4：样式方案识别）

## 主要样式方案

**Tailwind CSS + 自定义 CSS 设计系统（Apple 主题）双轨并存，组件库视觉经 CSS 变量覆盖。**

| 层 | 技术 | 文件 | 说明 |
| :--- | :--- | :--- | :--- |
| Utility 层 | Tailwind CSS ^3.4.18 | `frontend/src/style.css`（`@tailwind base/components/utilities`） | `tailwind.config.cjs` content 指向 `index.html` + `frontend/src/**/*`；`theme.extend` 为空（无自定义主题扩展）、无插件 |
| 设计令牌 | CSS 自定义属性（原生 CSS 变量） | `frontend/src/styles/tokens.css`（486 行） | Apple 设计系统令牌：surface/foreground/border/accent/semantic/typography/spacing/radius/elevation/motion，注释声明"以 design-systems/apple/tokens.css 为唯一契约，不改值不改名" |
| 组件样式 | 原生 CSS 类（BEM 风格扁平类名） | `frontend/src/styles/components.css`（869 行） | 面板/按钮/表单/徽章/状态条/统计/列表/diff/表格 |
| 浮层与响应式 | 原生 CSS | `frontend/src/styles/overlays.css`（353 行） | 对话框/Toast/任务流/步骤条/折叠/锁定遮罩 + **全部响应式断点集中于此** |
| 组件库主题覆盖 | CSS 变量覆盖 | `frontend/src/styles/element-plus-apple.css`（611 行） | 覆盖 `--el-color-*` 等，使 el-* 对齐 Apple 令牌，保留 EP 交互与无障碍语义（e2e 依赖） |

**未检出**：Sass / Less / Styled Components / CSS Modules（无 `*.scss`、`*.less`、`*.module.*`、styled-components 依赖）。

## 样式加载顺序（契约）

`frontend/src/main.ts` 显式声明并执行：

1. `element-plus/dist/index.css` —— Element Plus 基础
2. `./style.css` —— Tailwind 指令
3. `./styles/tokens.css` + `./styles/components.css` + `./styles/overlays.css` —— Apple 设计系统（**覆盖 Tailwind preflight**）
4. `./styles/element-plus-apple.css` —— EP 主题覆盖（最终层）

## 主题与设计 Token

- **载体**：纯 CSS 变量，`:root` 定义（`tokens.css`），无 Sass 变量、无 Tailwind theme 扩展
- **主题方向**：Apple 设计系统——黑白中性骨架 + 单一蓝色强调（`--accent: #0071e3`）+ 圆角分层
- **关键令牌族**：
  - Surface：`--bg` / `--surface` / `--surface-warm`
  - Foreground：`--fg` / `--fg-2` / `--muted` / `--meta`
  - Accent 状态：`--accent-hover` / `--accent-active`
  - 语义色：`--success` / `--warn` / `--danger`
  - 字号阶梯 `--text-xs..4xl`、间距 `--space-1..12`、圆角 `--radius-sm/md/lg/pill`、section 节奏 `--section-y-desktop/tablet/phone`
- **EP 对齐**：`element-plus-apple.css` 将 `--el-color-primary` 等映射到同一色板
- **utility 补充**：`tokens.css` 尾部附带少量排版/边距 utility 类（`.dim` `.small` `.mono` `.mt-2` 等，含 `!important` 的 `.hidden`）

## 暗色模式支持

- **未检出**：源码无 `prefers-color-scheme`、`.dark`、`data-theme`、`darkMode` 配置（grep 全量命中为空）；`tailwind.config.cjs` 无 `darkMode` 字段。
- 结论：**当前无暗色模式** → `<!-- TODO: 待确认 -->`（如需支持属新工作）。

## 全局样式（reset / normalize / utility）

- **Reset**：Tailwind preflight（`@tailwind base`），随后被 Apple 设计系统层部分覆盖（main.ts 注释明确此意图）
- **全局基础**：`#app { min-height: 100vh }`（style.css 中仅存的少量应用级补充）
- **无独立 reset/normalize 文件**（无 normalize.css、modern-reset 依赖）
- **Utility**：Tailwind 工具类 + tokens.css 尾部自定义排版/间距类

## 响应式断点

- 集中于 `styles/overlays.css` 响应式区（加载顺序见 main.ts 注释，CLAUDE.md 亦声明此约定）：
  - `min-width: 1680px`（宽屏）
  - `max-width: 1279px` / `1100px` / `1023px` / `900px` / `640px`
  - 另含 `prefers-reduced-motion: reduce` 动效降级
- Tailwind 默认断点未在 config 中定制（`theme.extend` 为空）。

## 组件库

| 组件库 | 版本 | 接入方式 |
| :--- | :--- | :--- |
| Element Plus | ^2.11.8 | `main.ts` 全量注册 `use(ElementPlus)` + 全量 CSS 导入；视觉经 `element-plus-apple.css` 覆盖为 Apple 主题；**保留 EP 的 DOM 结构与无障碍语义（e2e 依赖 el-* 结构）** |

**未检出**其他组件库（Ant Design / Vant / Element（Vue2）/ mand-mobile 等）。

## 关键约定（供后续修改参考）

- 样式改动优先落 `styles/` 设计系统层；`style.css` 只放应用级补充
- 响应式断点只加在 `overlays.css` 响应式区
- 新增 EP 视觉覆盖写 `element-plus-apple.css`，不改 EP 源
- 令牌不改名不改值（tokens.css 契约注释）；颜色/间距优先用 `var(--*)`
