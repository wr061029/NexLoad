import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发时前后端分开跑：Vite 起 5173，把 /api 和 /ws 转发到 uvicorn 的 8388。
// 生产环境不走这里 —— 由 nginx（阶段 4）负责静态资源 + 反代。
export default defineConfig({
  plugins: [vue()],
  server: {
    // 显式绑 IPv4：默认的 "localhost" 在某些 Windows 上只监听 ::1，
    // 127.0.0.1 会连不上，排查起来很浪费时间。
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8388',
        changeOrigin: false,
      },
      '/ws': {
        target: 'ws://127.0.0.1:8388',
        ws: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})
