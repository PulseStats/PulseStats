import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` serves the panel on :5173 and forwards /api to the daemon's web API, so the browser sees one
// origin and the session cookie just works. In production the panel is static files behind the same reverse
// proxy as the API (see web/README.md); VITE_API_URL only matters when they really are on different origins.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "")   // "." = this folder; no @types/node needed;
  const target = env.PULSESTATS_API_URL || "http://127.0.0.1:5000";
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: { "/api": { target, changeOrigin: true } },
    },
    build: { outDir: "dist", sourcemap: true },
  };
});
