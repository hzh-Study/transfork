#!/usr/bin/env node
// 隔离 E2E：在独立后端(8002) + 独立库(offresume_e2e)上跑真后端 Playwright 全套。
//
// 为什么必须隔离：delete-and-clear 用例会调用 DELETE /api/clear-all 清空整库
// （含模型配置与 API Key）。直接对开发库跑 npm run test:e2e 会删掉本地开发数据。
//
// 用法：npm run test:e2e:isolated
// 结束后如需恢复开发前端：npm run dev（脚本会停掉占用5173的 vite 以免其代理指向开发库）
import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, unlinkSync } from 'node:fs'
import { setTimeout as delay } from 'node:timers/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { acquireLock, releaseLock } from './e2e-lock.mjs'

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)))
const BACKEND_PORT = 8002
const VITE_PORT = 5173
const BACKEND_URL = `http://127.0.0.1:${BACKEND_PORT}`
const reportPath = 'test-results/e2e-real-report.json'
const reportFile = path.join(ROOT, reportPath)
mkdirSync(path.dirname(reportFile), { recursive: true })
const hasSpecFilter = process.argv.slice(2).some((arg) => !arg.startsWith('--'))

function pythonExe() {
  const winVenv = path.join(ROOT, '.venv', 'Scripts', 'python.exe')
  const posixVenv = path.join(ROOT, '.venv', 'bin', 'python')
  if (existsSync(winVenv)) return winVenv
  if (existsSync(posixVenv)) return posixVenv
  return process.platform === 'win32' ? 'python' : 'python3'
}

function portPid(port) {
  if (process.platform === 'win32') {
    const r = spawnSync(
      'powershell.exe',
      ['-NoProfile', '-Command', `(Get-NetTCPConnection -LocalPort ${port} -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess`],
      { encoding: 'utf8' },
    )
    const pid = parseInt((r.stdout || '').trim(), 10)
    return Number.isFinite(pid) && pid > 0 ? pid : null
  }
  const r = spawnSync('sh', ['-c', `lsof -ti:${port} -sTCP:LISTEN 2>/dev/null | head -1`], { encoding: 'utf8' })
  const pid = parseInt((r.stdout || '').trim(), 10)
  return Number.isFinite(pid) && pid > 0 ? pid : null
}

function killPid(pid) {
  if (process.platform === 'win32') {
    spawnSync('powershell.exe', ['-NoProfile', '-Command', `Stop-Process -Id ${pid} -Force`])
  } else {
    try { process.kill(pid, 'SIGTERM') } catch {}
  }
}

async function waitForHealth(port, timeoutMs = 45000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/api/health`, { signal: AbortSignal.timeout(1000) })
      if (response.ok) return true
    } catch {}
    await delay(300)
  }
  return false
}


function encryptionKey() {
  if (process.env.OFFRESUME_ENCRYPTION_KEY) return process.env.OFFRESUME_ENCRYPTION_KEY
  const sibling = path.join(ROOT, '.local', 'offresume-env', 'enc.key')
  if (existsSync(sibling)) return readFileSync(sibling, 'utf8').trim()
  const r = spawnSync(pythonExe(), ['-c', 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'], {
    encoding: 'utf8',
  })
  return (r.stdout || '').trim()
}

async function main() {
  // 0) E2E 互斥锁（docs/e2e.md）：多 agent/多终端并行时串行化，活锁等待、陈旧接管
  if (!(await acquireLock('isolated-e2e', { waitSec: Number(process.env.E2E_LOCK_WAIT_SEC || 900) }))) {
    process.exit(1)
  }
  process.on('exit', () => releaseLock())

  // 1) 停掉占用5173的 vite：其代理可能指向开发库（8000），复用会破坏隔离
  const vitePid = portPid(VITE_PORT)
  if (vitePid) {
    console.log(`[isolated-e2e] 停止现有 vite (pid ${vitePid})，避免其代理指向开发库`)
    killPid(vitePid)
    await delay(800)
  }

  // 2) 起隔离后端
  const logPath = path.join(ROOT, 'isolated-e2e-backend.log')
  const { openSync } = await import('node:fs')
  const logFd = openSync(logPath, 'w')
  const backend = spawn(
    pythonExe(),
    ['-m', 'uvicorn', 'app.main:app', '--app-dir', 'backend', '--host', '127.0.0.1', '--port', String(BACKEND_PORT),
      // 主仓实证：默认5s空闲即关连接，客户端(Vite/node>=19 keep-alive)复用已关
      // socket 在 Windows 上静默丢请求；75s 使测试流内复用始终有效
      '--timeout-keep-alive', '75'],
    {
      cwd: ROOT,
      env: {
        ...process.env,
        DATABASE_URL:
          process.env.E2E_DATABASE_URL ||
          'mysql+aiomysql://offresume:offresume@127.0.0.1:3306/offresume_e2e?charset=utf8mb4',
        OFFRESUME_ENCRYPTION_KEY: encryptionKey(),
      },
      stdio: ['ignore', logFd, logFd],
      detached: false,
    },
  )
  console.log(`[isolated-e2e] 隔离后端启动中 (port ${BACKEND_PORT}, db offresume_e2e)…`)
  const healthy = await waitForHealth(BACKEND_PORT, 45000)
  if (!healthy) {
    console.error('[isolated-e2e] 隔离后端未能就绪，日志：')
    console.error(readFileSync(logPath, 'utf8').slice(-3000))
    backend.kill()
    process.exit(1)
  }

  // 3) 跑真后端全套（串行，代理指向隔离后端）
  let code = 1
  try { unlinkSync(reportFile) } catch {}
  try {
    const playwright = spawn('npx', ['playwright', 'test', '--workers=1', ...process.argv.slice(2)], {
      cwd: ROOT,
      shell: process.platform === 'win32',
      stdio: 'inherit',
      env: { ...process.env, API_PROXY_TARGET: BACKEND_URL, E2E_REPORT_JSON: reportPath },
    })
    code = await new Promise((resolve) => playwright.on('exit', (c) => resolve(c ?? 1)))
    if (code === 0) {
      // 统一报告预算/白名单校验（scripts/e2e-budgets.json 单一事实源）
      const profile = hasSpecFilter ? 'targeted' : 'real'
      const check = spawnSync(process.execPath, ['scripts/check-playwright-report.mjs', reportPath, profile], { cwd: ROOT, stdio: 'inherit' })
      if (check.status !== 0) code = check.status ?? 1
    }
  } finally {
    try { unlinkSync(reportFile) } catch {}
    backend.kill()
    if (code !== 0) {
      console.error('[isolated-e2e] 隔离后端日志尾部：')
      console.error(readFileSync(logPath, 'utf8').slice(-3000))
    }
    console.log('[isolated-e2e] 完成。恢复开发前端：npm run dev')
  }
  process.exit(code)
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
