/**
 * UI 布局诊断截图循环（retro S4）
 * 用法：node .scratch/ui-review/shots.mjs [--label=before|after] [视口名过滤]
 * 输出：.scratch/ui-review/shots/[label/]<route>--<viewport>.png + console 错误汇总
 *
 * 注意：
 * - 改动前后对比必须带 --label 分目录（before/after 同名直出会互相覆盖，基线会丢）
 * - 先跑本脚本、后跑 npm run test:e2e:isolated——isolated e2e 会停掉 5173 的 vite
 */
import { chromium } from 'playwright'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import fs from 'node:fs'

const BASE = 'http://127.0.0.1:5173'
const HERE = path.dirname(fileURLToPath(import.meta.url))
const args = process.argv.slice(2)
const labelArg = args.find((arg) => arg.startsWith('--label='))
const label = labelArg ? labelArg.slice('--label='.length) : ''
const vpFilter = args.find((arg) => !arg.startsWith('--label='))
const OUT = path.join(HERE, 'shots', ...(label ? [label] : []))
fs.mkdirSync(OUT, { recursive: true })

const VIEWPORTS = [
  { name: 'sm-1024x768', width: 1024, height: 768 },
  { name: 'md-1440x900', width: 1440, height: 900 },
  { name: 'lg-1920x1080', width: 1920, height: 1080 },
  { name: 'xl-2560x1440', width: 2560, height: 1440 },
  { name: 'narrow-800x900', width: 800, height: 900 },
]

const ROUTES = [
  ['01-home', '/'],
  ['02-career-profile', '/career-profile'],
  ['03-identity', '/identity'],
  ['04-diagnosis', '/diagnosis'],
  ['05-matching', '/matching'],
  ['06-targeted-optimization', '/targeted-optimization'],
  ['07-interview', '/interview'],
  ['08-job-documents', '/job-documents'],
  ['09-ats', '/ats'],
  ['10-risk', '/risk'],
  ['11-results', '/results'],
  ['12-models', '/settings/models'],
  ['13-templates', '/settings/templates'],
  ['14-instance', '/settings/instance'],
  ['15-backup', '/settings/backup'],
]

const browser = await chromium.launch()
const consoleErrors = []

for (const vp of VIEWPORTS) {
  if (vpFilter && !vp.name.includes(vpFilter)) continue
  const context = await browser.newContext({
    viewport: { width: vp.width, height: vp.height },
    deviceScaleFactor: 1,
  })
  const page = await context.newPage()
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(`[${vp.name}] ${msg.text().slice(0, 200)}`)
  })

  for (const [routeName, routePath] of ROUTES) {
    await page.goto(`${BASE}${routePath}`, { waitUntil: 'networkidle', timeout: 20000 })
    await page.waitForTimeout(400) // 等过渡/异步渲染稳定
    const h1 = (await page.locator('h1').first().textContent())?.trim() ?? '(no h1)'
    console.log(`\n[${vp.name}] ${routeName} → h1: ${h1}`)
    const file = path.join(OUT, `${routeName}--${vp.name}.png`)
    await page.screenshot({ path: file, fullPage: true })
    process.stdout.write('.')
  }
  await context.close()
  console.log(` ${vp.name} done`)
}

await browser.close()

const errFile = path.join(HERE, 'console-errors.txt')
fs.writeFileSync(errFile, consoleErrors.length ? [...new Set(consoleErrors)].join('\n') : '(no console errors)\n')
console.log(`shots → ${OUT}`)
console.log(`console errors → ${errFile} (${consoleErrors.length})`)
