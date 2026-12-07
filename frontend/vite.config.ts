import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

const envDir = fileURLToPath(new URL('..', import.meta.url))

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, envDir, ['API_PROXY_TARGET'])

  return {
    plugins: [react(), tailwindcss()],
    envDir,
    build: {
      rollupOptions: {
        output: {
          // Framework code changes rarely: keep it in its own long-cached chunk.
          // Recharts stays with the lazily loaded analytics route.
          manualChunks: (id: string) => /[\\/]node_modules[\\/](react|react-dom|react-router|scheduler|@tanstack)[\\/]/.test(id) ? 'vendor' : undefined,
        },
      },
    },
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target: env.API_PROXY_TARGET || 'http://127.0.0.1:8000',
          changeOrigin: true,
          // Tell the API which browser sent the request, so sign-in limits count
          // each client separately. The API trusts this header from the proxy, so
          // replace any value the browser sent: a browser could forge it.
          configure: proxy => {
            proxy.on('proxyReq', (proxyReq, req) => {
              const address = req.socket.remoteAddress
              if (address) proxyReq.setHeader('X-Forwarded-For', address)
              else proxyReq.removeHeader('X-Forwarded-For')
            })
          },
        },
      },
    },
    test: {
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      clearMocks: true,
    },
  }
})
