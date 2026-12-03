import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  base: './',
  plugins: [react()],
  build: {
    assetsInlineLimit(filePath) {
      // Qt serves fonts from the application origin under font-src 'self'.
      if (/\.(?:woff2?|ttf)$/i.test(filePath)) return false
    },
  },
})
