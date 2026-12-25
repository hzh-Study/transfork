import { existsSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import path from 'node:path'

const root = process.cwd()
const candidates = process.platform === 'win32'
  ? [path.join(root, '.venv', 'Scripts', 'python.exe'), 'python']
  : [path.join(root, '.venv', 'bin', 'python'), 'python3', 'python']
const python = candidates.find((candidate) => candidate === 'python' || candidate === 'python3' || existsSync(candidate))
if (!python) throw new Error('找不到 Python 解释器；请先创建仓库 .venv。')
const result = spawnSync(python, ['-m', 'pytest', ...process.argv.slice(2)], { stdio: 'inherit', cwd: root })
process.exit(result.status ?? 1)
