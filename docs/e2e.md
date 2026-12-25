# E2E 运维

跑或改 Playwright 套件前读本文件。CI（Linux、干净容器）与本机（Windows、宿主扫描窗）环境差异见文末。

## 跑哪条命令

- **真后端全套**：`npm run test:e2e:isolated` — 起独立后端(8002)+独立库(`offresume_e2e`)，并清理 5173。
- **mock 全套**：`npm run test:e2e:mock` — 起 mock-api(18080)，workers 默认 1（与 CI 对齐；mock-api 是单进程有状态内存后端）。
- **裸 `npm run test:e2e` 对本地是禁区**：直打开发库，其中的 clear-all 用例会清空本地开发数据。CI 的裸跑是受控容器特例，本地不用。
- 单 spec：`npm run test:e2e:isolated -- frontend/e2e/<file>.spec.ts`（mock 同理）。

## 互斥锁（runner 自动执行）

两个 runner 起跑时都会自动 `acquire`（默认等 900s，`E2E_LOCK_WAIT_SEC` 可调），结束时释放——多 agent/多终端并行时自动串行化，无需手工纪律。

- 手动跑 Playwright 前：`node scripts/e2e-lock.mjs acquire <标签>`（进程常驻持有，另一终端 `release`，Ctrl+C 退出）
- 查看状态：`node scripts/e2e-lock.mjs status`（锁持有者+年龄+三端口占用者 cmdline+孤儿 mock 标记）
- 应急清除他人残留锁：`node scripts/e2e-lock.mjs release --force`
- 判定：pid 已死或年龄 >15min 视为陈旧，任何后续 acquire 自动接管

## 断言预算族（`frontend/e2e/helpers.ts`）

- `NETWORK_ASSERT_TIMEOUT = 45_000`：点击/提交等**跟随网络**的动作之后的状态断言一律引用它。依据：主仓实测浏览器→vite→后端往返在宿主扫描窗可达 25–35s，默认 5s 必然误报。
- `FILE_WALL_TIMEOUT = 300_000`：单文件 `describe` 聚合墙，须 ≥ 文件内各断言预算之和。
- 新 spec 不自造预算字面量——`timeout:` 后接数字由 eslint 机械拦截（`eslint.config.mjs` 的 `no-restricted-syntax`，CODING_STANDARDS 规则 6 的机械面）。确需第三档（如等待自有请求完成的 60s）用具名常量：helpers.ts 导出，或 spec 顶部 `const` 并注实测依据（例：ats-check 的 `DETECT_DONE_TIMEOUT`）。

## 可控模型服务桩（`frontend/e2e/mock-model.ts`）

`createServer` 形样板（任务生命周期、JSON 信封、SSE 写入）已收敛在 `mock-model.ts`，经 `helpers.ts` re-export。新 spec 一律从 `./helpers` 导入，勿复制粘贴（CODING_STANDARDS 规则 4）；只有 handler 存在实质差异（failFirst、内容路由、交替输出等）时才把变体留在 spec 内。

## 私有 e2e 库

共享 `offresume_e2e` 会被前序 spec 的 clear-all/并发互踩。定向复跑用私库：

```sh
# 例（portable mysql.exe 建库后）。必须传完整 DATABASE_URL——runner 原样透传给后端，
# 裸库名会让后端起不来；省略号前缀即 mysql+aiomysql://offresume:offresume@127.0.0.1:3306/
E2E_DATABASE_URL=mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume_v1_0N_e2e?charset=utf8mb4 npm run test:e2e:isolated -- frontend/e2e/<file>.spec.ts
```

## Worktree（子代理/分支开发）

- worktree 没有 `node_modules`/`.venv`：用 **PowerShell** `New-Item -ItemType Junction` 建到主仓（Git Bash 里 `cmd //c mklink` 会建出 `C:\C:\...` 坏链 → vite `cacheDir` ENOENT → 页面白屏全超时；坏链症状即此，重建即可）。
- vite `cacheDir` 已是树内本地（`frontend/.vite-cache/`，已 gitignore），跨树不共享。

## 已知宿主问题与假绿两型

- **runner 健康门禁**：mock 与 isolated runner 均轮询 `/api/health`；仅端口监听不算就绪。真后端用例不会因 health 失败而 skip，测试应由 runner 的启动阶段直接失败。
- **Mock 覆盖范围**：每轮核对 passed/skipped 数。按 `MOCK_API` 明确跳过的真后端专属旅程是预期值；mock 可运行的流程须实际执行并通过。
- **任务取消测试**：先等模型桩收到请求或观察到部分输出，再取消；断言迟到响应处理结束后状态仍正确。不要用固定 `sleep` 猜测任务阶段。
- **测试库清理**：pytest fixture 从 SQLAlchemy `Base.metadata` 清理；新增模型无需维护单独表名清单。独立进程重启测试可导入同一 metadata 生成的 `TABLES`。

- **宿主扫描窗**（疑 Defender 实时扫描整合仓）：请求 25–35s 才到。根治建议（需管理员）：给 Defender 加排除——仓库树、`node_modules`、`frontend/.vite-cache`、Playwright profile。预算族只是缓冲，不是根治。
- **假绿 A**：18080 上死 mock → 守卫全 skip 且 exit 0。runner 已预清端口并等待 health。
- **假绿 B**：5173 上他树/历史 vite（代理指向已死端口）被 `reuseExistingServer` 复用。runner 已预杀 5173；手动跑前先 `e2e-lock.mjs status`。
- Windows 下 `kill(-pid)` 进程组杀不掉 mock → 每轮留孤儿；runner 已按 pid 杀 + 预清双保险。
