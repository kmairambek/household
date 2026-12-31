import { serviceWorker } from "./scripts/service-worker.ts";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({
  plugins: [react(), serviceWorker()],
  build: {
    assetsInlineLimit: 0,
    rollupOptions: { input: { main: "index.html", telegram: "tg/index.html" } },
  },
  server: {
    port: 5178,
    strictPort: true,
    proxy: {
      "/api": { target: "http://127.0.0.1:8091" },
      "/mcp": { target: "http://127.0.0.1:8091" },
      "/.well-known": { target: "http://127.0.0.1:8091" },
    },
  },
});
