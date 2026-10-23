// 用途：配置 PC 前端构建；T-001 骨架。
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api/v3': { target: 'http://127.0.0.1:8050', changeOrigin: false } } },
})
