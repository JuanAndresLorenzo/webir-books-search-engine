import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    host: true,
    watch: {
      usePolling: true, // Permite que el hot-reload funcione correctamente en Docker (Windows/macOS)
    },
  },
})
