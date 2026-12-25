import { readFileSync } from 'node:fs'
import { globSync } from 'node:fs'
import path from 'node:path'
import ts from 'typescript'

const root = process.cwd()
const files = globSync('frontend/e2e/**/*.spec.ts', { cwd: root })
const errors = []

for (const relativePath of files) {
  const fullPath = path.join(root, relativePath)
  const source = readFileSync(fullPath, 'utf8')
  const file = ts.createSourceFile(fullPath, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS)
  function visit(node) {
    if (ts.isCallExpression(node) && node.expression.getText(file) === 'test.skip') {
      const condition = node.arguments[0]?.getText(file) ?? ''
      const line = file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1
      const isMockModeSplit = /process\.env\.MOCK_API\s*(?:===|!==)\s*['"]1['"]/.test(condition)
      const isExplicitOptIn = /process\.env\.\w+_E2E\s*!==?\s*['"]1['"]/.test(condition)
      if (!isMockModeSplit && !isExplicitOptIn) {
        errors.push(`${relativePath}:${line}: skip 条件必须是 MOCK_API 模式分流或显式 *_E2E opt-in。`)
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(file)
}

if (errors.length) {
  console.error(errors.join('\n'))
  process.exit(1)
}
console.log(`e2e-skip-check: 通过（检查 ${files.length} 个 spec）`)
