import { spawn, spawnSync } from 'node:child_process'
import { setTimeout as delay } from 'node:timers/promises'
import { acquireLock, releaseLock } from './e2e-lock.mjs'

process.env.API_PROXY_TARGET = 'http://127.0.0.1:18080'
process.env.MOCK_API = '1'

// E2E 互斥锁（docs/e2e.md）：与 isolated 套件共用一把锁，串行化端口 8002/5173/18080
if (!(await acquireLock('mock-e2e', { waitSec: Number(process.env.E2E_LOCK_WAIT_SEC || 900) }))) {
  process.exit(1)
}
process.on('exit', () => releaseLock())

// 清理占用 18080 的残留 mock：历史孤儿（Windows 下进程组 kill 失效）或他树
// 的 mock。node 二次 bind 会 EADDRINUSE 顶掉本次 spawn，测试随后驱动的是
// 错误后端（旧代码/ wedged 孤儿）——delete-and-clear 双 toast 红即此签名。
function killPortHolder(port) {
  if (process.platform === 'win32') {
    const query = spawnSync(
      'powershell.exe',
      ['-NoProfile', '-Command', `(Get-NetTCPConnection -LocalPort ${port} -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess`],
      { encoding: 'utf8' },
    )
    const pid = parseInt((query.stdout || '').trim(), 10)
    if (Number.isFinite(pid) && pid > 0) {
      spawnSync('powershell.exe', ['-NoProfile', '-Command', `Stop-Process -Id ${pid} -Force`])
    }
  } else {
    spawnSync('sh', ['-c', `lsof -ti:${port} -sTCP:LISTEN | xargs -r kill`])
  }
}

// 5173 上的残留 vite（他树/历史会话）代理目标可能是8000/8002等已死端口：
// playwright reuseExistingServer 会直接复用它 → 页面经错误代理拿不到 /api，
// health 守卫失败会让用例整批 skip（假绿）。与 run-isolated 对5173的清理一致。
killPortHolder(5173)
killPortHolder(18080)
await delay(300)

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
  // Windows 不支持负 pid 进程组 kill（会抛错被吞）→ 孤儿 mock 由此产生；
  // 直接按 pid 终止，配合开头的 killPortHolder 双保险
  if (process.platform === 'win32') {
    try { process.kill(mock.pid) } catch {}
  } else {
    try { process.kill(-mock.pid) } catch {}
  }
  process.exit(code ?? 0)
})
