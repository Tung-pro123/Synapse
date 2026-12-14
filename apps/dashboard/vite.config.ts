import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const backendTarget = process.env.SYNAPSE_VITE_BACKEND || 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      cn: fileURLToPath(new URL('./src/lib/utils.ts', import.meta.url)),
    },
  },
  server: {
    host: 'localhost',
    port: 5180,
    strictPort: true,
    proxy: {
      '/api': {
        target: backendTarget,
        changeOrigin: true,
      },
      '/ws': {
        target: backendTarget,
        ws: true,
        changeOrigin: true,
      },
    },
  },
})
