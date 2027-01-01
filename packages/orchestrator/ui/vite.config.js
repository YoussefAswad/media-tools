import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";

// Built into the Python package, which serves the page at /next and these files at /next-assets.
// `npm run dev` passes everything else on to an orchestrator running on this machine.
export default defineConfig(({ command }) => ({
  plugins: [svelte()],
  base: command === "build" ? "/next-assets/" : "/",
  build: { outDir: "../src/orchestrator/web/next", emptyOutDir: true, assetsDir: "" },
  server: { proxy: { "^/(ui|picture|app-icon|jobs|queue|worker|login|static)": "http://127.0.0.1:8000" } },
}));
