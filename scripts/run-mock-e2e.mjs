import { spawn } from 'node:child_process'
import { setTimeout as delay } from 'node:timers/promises'

process.env.API_PROXY_TARGET = 'http://127.0.0.1:18080'
process.env.MOCK_API = '1'

const mock = spawn('node', ['scripts/mock-api.mjs'], { stdio: 'inherit', detached: true })
await delay(2000)

const playwright = spawn('npx', ['playwright', 'test', ...process.argv.slice(2)], { stdio: 'inherit', shell: true })

playwright.on('exit', (code) => {
  try { process.kill(-mock.pid) } catch {}
  process.exit(code ?? 0)
})
