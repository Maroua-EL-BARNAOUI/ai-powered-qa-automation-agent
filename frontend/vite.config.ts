import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const backend = process.env.QA_VITE_API_TARGET ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: { '/api': { target: backend, changeOrigin: false } },
  },
  preview: { proxy: { '/api': { target: backend, changeOrigin: false } } },
})
