#!/usr/bin/env node
// E2E 互斥锁（协议见 docs/e2e.md）：acquire / release / status。
// 锁文件默认 <repo>/.e2e.lock，E2E_LOCK_FILE 可覆盖。
// 活性判定：pid 存活且年龄 <15min 视为持有中；否则视为陈旧可接管。
import { spawnSync } from 'node:child_process'
import { readFileSync, writeFileSync, unlinkSync } from 'node:fs'
import { setTimeout as delay } from 'node:timers/promises'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)))
const LOCK_FILE = process.env.E2E_LOCK_FILE || path.join(ROOT, '.e2e.lock')
const STALE_MS = 15 * 60 * 1000
const E2E_PORTS = [8002, 5173, 18080]

function pidAlive(pid) {
  try {
    process.kill(pid, 0)
    return true
  } catch (e) {
    return e.code === 'EPERM'
  }
}

function readLock() {
  try {
    const data = JSON.parse(readFileSync(LOCK_FILE, 'utf8'))
    return typeof data.pid === 'number' && typeof data.started === 'number' ? data : null
  } catch {
    return null
  }
}

/** 尝试原子获取；被活锁占用时等待至多 waitSec 秒后放弃。返回是否持有。 */
export async function acquireLock(ticket, { waitSec = 900 } = {}) {
  const deadline = Date.now() + waitSec * 1000
  for (;;) {
    try {
      writeFileSync(LOCK_FILE, JSON.stringify({ pid: process.pid, ticket, started: Date.now() }), { flag: 'wx' })
      console.log(`[e2e-lock] acquired: ${ticket} (pid ${process.pid})`)
      return true
    } catch (e) {
      if (e.code !== 'EEXIST') throw e
      const cur = readLock()
      if (!cur) {
        // 竞态下的撕裂文件：删除重试
        try { unlinkSync(LOCK_FILE) } catch {}
        continue
      }
      const age = Date.now() - cur.started
      if (!pidAlive(cur.pid) || age > STALE_MS) {
        console.warn(`[e2e-lock] 接管陈旧/死持有者: ${JSON.stringify(cur)}`)
        try { unlinkSync(LOCK_FILE) } catch {}
        continue
      }
      if (cur.pid === process.pid) return true // 幂等
      if (Date.now() >= deadline) {
        console.error(
          `[e2e-lock] 被占用: ${cur.ticket} (pid ${cur.pid}, ${Math.round(age / 1000)}s)。` +
            `查看状态: node scripts/e2e-lock.mjs status`,
        )
        return false
      }
      await delay(5000)
    }
  }
}

/** 仅持有者本进程可释放；他人持有时拒绝（--force 应急清除）。 */
export function releaseLock({ force = false } = {}) {
  const cur = readLock()
  if (!cur) return true
  if (!force && cur.pid !== process.pid) {
    console.error(`[e2e-lock] 拒绝释放: 由 ${cur.ticket} (pid ${cur.pid}) 持有；应急清除加 --force`)
    return false
  }
  try { unlinkSync(LOCK_FILE) } catch {}
  console.log(force ? `[e2e-lock] force-released ${cur.ticket} (pid ${cur.pid})` : '[e2e-lock] released')
  return true
}

function portPid(port) {
  if (process.platform === 'win32') {
    const r = spawnSync('netstat', ['-ano'], { encoding: 'utf8' })
    for (const line of (r.stdout || '').split(/\r?\n/)) {
      if (line.includes(`:${port}`) && /LISTENING/i.test(line)) {
        const pid = parseInt(line.trim().split(/\s+/).pop(), 10)
        if (Number.isFinite(pid) && pid > 0) return pid
      }
    }
    return null
  }
  const r = spawnSync('sh', ['-c', `lsof -ti:${port} -sTCP:LISTEN 2>/dev/null | head -1`], { encoding: 'utf8' })
  const pid = parseInt((r.stdout || '').trim(), 10)
  return Number.isFinite(pid) && pid > 0 ? pid : null
}

function pidCmdline(pid) {
  if (process.platform !== 'win32') return ''
  const r = spawnSync(
    'powershell.exe',
    ['-NoProfile', '-Command', `(Get-CimInstance Win32_Process -Filter 'ProcessId=${pid}').CommandLine`],
    { encoding: 'utf8' },
  )
  return (r.stdout || '').trim()
}

function status() {
  const cur = readLock()
  if (!cur) {
    console.log('lock: 空闲')
  } else {
    const age = Math.round((Date.now() - cur.started) / 1000)
    const flags = [pidAlive(cur.pid) ? 'ALIVE' : 'DEAD', age > 900 ? 'STALE' : 'FRESH'].join(' ')
    console.log(`lock: ${cur.ticket} pid=${cur.pid} age=${age}s ${flags}`)
  }
  for (const port of E2E_PORTS) {
    const pid = portPid(port)
    if (!pid) {
      console.log(`port ${port}: 空闲`)
      continue
    }
    const cmd = pidCmdline(pid)
    const orphan = port === 18080 && /mock-api/.test(cmd) ? ' [ORPHAN-MOCK?]' : ''
    console.log(`port ${port}: pid=${pid}${orphan}${cmd ? ` :: ${cmd.slice(0, 160)}` : ''}`)
  }
}

async function main() {
  const [verb, ...rest] = process.argv.slice(2)
  if (verb === 'acquire') {
    const waitIdx = rest.indexOf('--wait')
    const waitSec = waitIdx >= 0 ? parseInt(rest[waitIdx + 1], 10) || 900 : 900
    const ticket = rest.filter((a, i) => i !== waitIdx && i !== waitIdx + 1).join(' ') || 'manual'
    if (!(await acquireLock(ticket, { waitSec }))) process.exit(1)
    // 手动持有：进程常驻直到被杀（活性判定靠 pid 存活）；释放用另一终端 release 或 --force
    console.log('[e2e-lock] 手动持有中（保持本进程存活；另一终端 release，或 Ctrl+C 退出）')
    process.on('SIGINT', () => {
      releaseLock()
      process.exit(0)
    })
    setInterval(() => {}, 1 << 30)
    return
  }
  if (verb === 'release') {
    process.exit(releaseLock({ force: rest.includes('--force') }) ? 0 : 1)
  }
  if (verb === 'status') {
    status()
    process.exit(0)
  }
  console.error(
    '用法: node scripts/e2e-lock.mjs <acquire [ticket] [--wait 秒] | release [--force] | status>',
  )
  process.exit(2)
}

// 作为 CLI 直接运行时才执行；被 runner import 时只导出函数
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  await main()
}
