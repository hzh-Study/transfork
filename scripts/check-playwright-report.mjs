import { readFileSync } from 'node:fs'
import path from 'node:path'

const [, , reportPath, profile = 'real'] = process.argv
if (!reportPath) throw new Error('用法：node scripts/check-playwright-report.mjs <report.json> [real|mock]')
const budgets = JSON.parse(readFileSync(path.join(process.cwd(), 'scripts/e2e-budgets.json'), 'utf8'))
const budget = budgets[profile]
if (!budget) throw new Error(`未知 E2E 报告预算：${profile}`)
const report = JSON.parse(readFileSync(reportPath, 'utf8'))
const tests = []
function visit(suite) {
  for (const spec of suite.specs ?? []) {
    for (const test of spec.tests ?? []) tests.push({ title: `${suite.title ?? ''} ${spec.title}`, status: test.status, annotations: test.annotations ?? [], results: test.results ?? [] })
  }
  for (const child of suite.suites ?? []) visit(child)
}
for (const suite of report.suites ?? []) visit(suite)
const skipped = tests.filter((test) => test.status === 'skipped')
const failed = tests.filter((test) => test.status === 'unexpected' || test.status === 'failed')
const errors = []
if (budget.total !== null && tests.length !== budget.total) errors.push(`测试总数 ${tests.length} != 预算 ${budget.total}`)
if (budget.skipped !== null && skipped.length !== budget.skipped) errors.push(`跳过数 ${skipped.length} != 预算 ${budget.skipped}`)
const invalidSkips = skipped.filter((test) => {
  const reason = (test.annotations ?? []).find((annotation) => annotation.type === 'skip')?.description ?? ''
  return !/mock-api|该旅程依赖 mock-api|OFFRESUME_MIGRATION_E2E/.test(reason)
})
if (failed.length) errors.push(`失败数 ${failed.length}`)
if (invalidSkips.length) errors.push(`跳过原因不在白名单内 ${invalidSkips.length}`)
if (errors.length) {
  console.error(`playwright-report-check: 失败；${errors.join('；')}`)
  for (const test of invalidSkips) console.error(`  invalid skip: ${test.title}`)
  process.exit(1)
}
console.log(`playwright-report-check: 通过（${tests.length} tests, ${skipped.length} skipped）`)
