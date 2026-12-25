import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './frontend/e2e',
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
