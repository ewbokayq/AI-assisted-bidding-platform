import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/node_modules\/(?:@vue|vue|vue-router)\//.test(id)) return 'vue'
        }
      }
    }
  },
  server: {
    port: 5173
  }
})
