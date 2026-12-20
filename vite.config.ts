import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  // 每棵工作树独立的 vite 缓存（默认 node_modules/.vite 经 junction 指向共享的
  // 主仓 node_modules，多树并发 dev/build 会互踩缓存）；置于 frontend/ 下、
  // 配置文件相对路径解析，不入库（.gitignore）
  cacheDir: 'frontend/.vite-cache',
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
