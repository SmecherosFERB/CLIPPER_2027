import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = "http://127.0.0.1:8027";
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../clipper/static", emptyOutDir: true },
  server: { proxy: { "/api": api, "/fonts": api, "/emoji": api } },
});
