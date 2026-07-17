import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  base: "./",
  plugins: [react()],
  server: {
    // 生产/预览环境的域名请在这里添加，或用 env VITE_ALLOWED_HOSTS 覆盖
    allowedHosts: (process.env.VITE_ALLOWED_HOSTS || '').split(',').map(s => s.trim()).filter(Boolean),
  },
})
