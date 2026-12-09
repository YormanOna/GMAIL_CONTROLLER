import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const TOKEN_FILE = path.resolve(__dirname, '../app/data/.local_api_token')
const ALLOWED_DEV_ORIGINS = new Set(['http://localhost:5173', 'http://127.0.0.1:5173'])

function readLocalApiToken() {
  if (process.env.FINTRACK_LOCAL_TOKEN?.trim()) {
    return process.env.FINTRACK_LOCAL_TOKEN.trim()
  }
  try {
    if (fs.existsSync(TOKEN_FILE)) {
      return fs.readFileSync(TOKEN_FILE, 'utf-8').trim()
    }
  } catch {
    return ''
  }
  return ''
}

// https://vite.dev/config/
export default defineConfig({
  devtools: {
    apply: 'serve',
  },
  plugins: [react(), tailwindcss()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: false,
        configure: (proxy) => {
          proxy.on('proxyReq', (proxyReq, req) => {
            // Re-leer si el backend arranco despues de Vite y creo .local_api_token
            const origin = req.headers.origin
            if (origin && !ALLOWED_DEV_ORIGINS.has(origin)) {
              return
            }
            const token = readLocalApiToken()
            if (token) {
              proxyReq.setHeader('X-Local-Token', token)
            }
          })
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.js'],
    css: false,
  },
})
