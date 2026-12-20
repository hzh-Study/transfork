import { spawn } from 'node:child_process'
import { setTimeout as delay } from 'node:timers/promises'

process.env.API_PROXY_TARGET = 'http://127.0.0.1:18080'
process.env.MOCK_API = '1'

// mock 常驻进程不继承 stdio：管道模式下 'inherit' 会阻止 stdout EOF 导致脚本挂起
const mock = spawn('node', ['scripts/mock-api.mjs'], { stdio: 'ignore', detached: true })
await delay(2000)

// 与 CI 对齐默认串行（ci.yml: `test:e2e:mock -- --workers=1`）：mock-api 是单进程
// 有状态内存后端，并行 worker 会让跨文件用例互相清库/抢状态（如 delete-and-clear
// 的 clear-all 擦掉 job-targets 正在断言的数据），也把 UI 等待拉长到断言超时。
// 显式传入 --workers 时尊重调用方。
const userArgs = process.argv.slice(2)
if (!userArgs.includes('--workers')) userArgs.unshift('--workers=1')
const playwright = spawn('npx', ['playwright', 'test', ...userArgs], { stdio: 'inherit', shell: true })

playwright.on('exit', (code) => {
  try { process.kill(-mock.pid) } catch {}
  process.exit(code ?? 0)
})
