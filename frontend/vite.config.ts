/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const API_TARGET = process.env.SAARTHI_API_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    // The self-hosted fonts live in the repo's data/fonts (OFL), outside the frontend root.
    fs: { allow: [".", "../data/fonts"] },
    // Same-origin /api in the browser; the backend's Host allowlist accepts "localhost"/"127.0.0.1".
    proxy: { "/api": { target: API_TARGET, changeOrigin: false } },
  },
  build: { sourcemap: true },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["./src/test-setup.ts"],
    restoreMocks: true,
  },
});
