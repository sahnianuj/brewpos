import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // 6173, not Vite's default 5173. strictPort: fail if it's taken instead of drifting to another port,
  // because the HQ bridge's CORS list (hq/bridge.py WEBAPP_ORIGINS) only allows this one.
  server: { port: 6173, strictPort: true },
  preview: { port: 6173, strictPort: true },
})
