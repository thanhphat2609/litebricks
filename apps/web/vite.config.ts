import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run build` writes straight into the Python package so FastAPI can serve it.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../api/litebricks/ui/static", emptyOutDir: true, chunkSizeWarningLimit: 6000 },
  worker: { format: "es" },
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8000" } },
});
