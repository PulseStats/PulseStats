import { fileURLToPath } from "node:url";

import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` serves the panel on :5173 and forwards /api to the daemon's web API (PULSESTATS_API_URL, default
// http://127.0.0.1:5000), so the browser sees one origin and the session cookie just works. In production the
// panel is static files behind the same reverse proxy as the API (see web/README.md); VITE_API_BASE (read by
// src/api/client.ts) only matters when they really are on different origins.
export default defineConfig(({ mode }) => {
  // the folder of this file, not the shell's current directory: `npx vite --config web/vite.config.ts` from the
  // repository root still reads web/.env
  const envDir = fileURLToPath(new URL(".", import.meta.url));
  const env = loadEnv(mode, envDir, "");
  const target = env.PULSESTATS_API_URL || "http://127.0.0.1:5000";
  return {
    envDir,
    plugins: [react()],
    server: {
      port: 5173,
      proxy: { "/api": { target, changeOrigin: true } },
    },
    // no source maps in a production build: they would publish the whole source next to the bundle
    build: { outDir: "dist", sourcemap: mode !== "production" },
  };
});
