import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In Docker (production) all traffic flows through the nginx container which
// proxies /api/* to the backend service directly — no Vite proxy needed.
//
// The proxy config below is kept for LOCAL development (npm run dev outside Docker).
// Inside Docker the frontend is a built static bundle served by nginx.

export default defineConfig({
  plugins: [react()],
  server: {
    // Bind to all interfaces so the Vite dev server is reachable inside Docker
    host: '0.0.0.0',
    port: 3000,
    strictPort: true,
    proxy: {
      // 🔴 Long-running LLM endpoint (5 min timeout)
      '/api/query/ask': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
        ws: true,
        timeout: 300000,
        proxyTimeout: 300000,
      },
      // 🟢 All other API routes
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
        ws: true,
        timeout: 15000,
        proxyTimeout: 15000,
      },
    },
  },
  build: {
    // Emit source maps for easier debugging in production
    sourcemap: false,
    // Chunk size warning threshold (bytes)
    chunkSizeWarningLimit: 1000,
  },
})
