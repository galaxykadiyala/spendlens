import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { resolve } from 'node:path'

// Tailwind/PostCSS config is read once when the dev server starts. If it
// changes on disk (e.g. after `git pull`) while the server keeps running,
// Vite hot-reloads the new markup and CSS variables but Tailwind keeps
// generating utilities from the OLD config -- which can pair new light
// backgrounds with old hard-coded dark-theme text colours. Restart the
// dev server whenever those configs change so utilities always match.
function restartOnStyleConfigChange() {
  const watched = ['tailwind.config.js', 'postcss.config.js'].map((f) =>
    resolve(process.cwd(), f)
  )
  return {
    name: 'spendlens-restart-on-style-config-change',
    configureServer(server) {
      server.watcher.add(watched)
      server.watcher.on('change', (file) => {
        if (watched.includes(resolve(file))) {
          server.config.logger.info(
            '[spendlens] style config changed -- restarting dev server so Tailwind utilities are regenerated'
          )
          server.restart()
        }
      })
    },
  }
}

// Proxy /api to the FastAPI backend so the frontend can use relative URLs.
export default defineConfig({
  plugins: [react(), restartOnStyleConfigChange()],
  build: {
    rollupOptions: {
      output: {
        // Split heavy vendors out of the app chunk; pages are lazy-loaded
        // per route in App.jsx.
        manualChunks: {
          vendor: ['react', 'react-dom', 'react-router-dom'],
          charts: ['recharts'],
        },
      },
    },
  },
  server: {
    port: 5173,
    headers: { 'Cache-Control': 'no-store' },
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
