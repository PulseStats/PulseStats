import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { brotliCompressSync, gzipSync } from "node:zlib";

import { defineConfig, loadEnv, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

// Writes a .br and a .gz next to every bundle in dist/assets: the daemon sends those (WebAPI.PanelPath) instead of
// compressing the same file again for every visitor in the process that counts the stats. Only the hashed bundles,
// which never change: a copy of index.html would go stale if somebody edits it on the server.
function compressBundles(): Plugin {
  let assets = "";
  return {
    name: "pulsestats-compress-bundles",
    apply: "build",
    configResolved(config) {
      assets = join(config.root, config.build.outDir, config.build.assetsDir);
    },
    closeBundle() {
      for (const name of readdirSync(assets).filter((file) => /\.(js|css|svg)$/.test(file))) {
        const content = readFileSync(join(assets, name));
        writeFileSync(join(assets, `${name}.br`), brotliCompressSync(content));
        writeFileSync(join(assets, `${name}.gz`), gzipSync(content, { level: 9 }));
      }
    },
  };
}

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
    plugins: [react(), compressBundles()],
    server: {
      port: 5173,
      proxy: { "/api": { target, changeOrigin: true } },
    },
    // no source maps in a production build: they would publish the whole source next to the bundle
    build: { outDir: "dist", sourcemap: mode !== "production" },
  };
});
