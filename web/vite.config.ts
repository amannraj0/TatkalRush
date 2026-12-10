import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development, /api and /queue go to the local gateway (or straight to the API on :8000).
export default defineConfig({
  plugins: [react()],
  build: { sourcemap: false, target: "es2020", chunkSizeWarningLimit: 600 },
  server: {
    proxy: {
      "/api": { target: process.env.API_URL ?? "http://127.0.0.1:8080", changeOrigin: true },
      "/queue": { target: process.env.API_URL ?? "http://127.0.0.1:8080", changeOrigin: true },
    },
  },
});
