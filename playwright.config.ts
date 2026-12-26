import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './frontend/e2e',
  // CI flaky 容忍：连接测试等网络竞态重试 2 次（retro S1）。本地保持 0，不掩盖问题。
  // 报告检查（check-playwright-report.mjs）只统计 unexpected/failed，重试后通过的 flaky 不计失败。
  retries: process.env.CI ? 2 : 0,
  use: {
    baseURL: 'http://127.0.0.1:5173',
    browserName: 'chromium',
  },
  reporter: process.env.E2E_REPORT_JSON
    ? [['json', { outputFile: process.env.E2E_REPORT_JSON }], ['list']]
    : [['list']],
  webServer: {
    command: 'npm run dev',
    cwd: process.cwd(),
    url: 'http://127.0.0.1:5173',
    reuseExistingServer: !process.env.CI,
    timeout: 120000,
  },
})
