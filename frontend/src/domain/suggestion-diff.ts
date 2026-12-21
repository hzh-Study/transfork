/** 建议差异展示：原文与建议文本的逐行对比（LCS），供确认界面渲染。 */

export interface DiffLine {
  kind: 'same' | 'removed' | 'added'
  text: string
}

export function diffLines(original: string, proposed: string): DiffLine[] {
  const a = original.split('\n')
  const b = proposed.split('\n')
  const m = a.length
  const n = b.length
  const dp: number[][] = Array.from({ length: m + 1 }, () => Array<number>(n + 1).fill(0))
  for (let i = m - 1; i >= 0; i -= 1) {
    for (let j = n - 1; j >= 0; j -= 1) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }
  const lines: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      lines.push({ kind: 'same', text: a[i] })
      i += 1
      j += 1
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      lines.push({ kind: 'removed', text: a[i] })
      i += 1
    } else {
      lines.push({ kind: 'added', text: b[j] })
      j += 1
    }
  }
  while (i < m) {
    lines.push({ kind: 'removed', text: a[i] })
    i += 1
  }
  while (j < n) {
    lines.push({ kind: 'added', text: b[j] })
    j += 1
  }
  return lines
}
