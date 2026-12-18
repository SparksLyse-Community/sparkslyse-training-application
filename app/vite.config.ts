import { defineConfig } from "vite";

// Tauri sert l'interface sur le port 5173 en développement
export default defineConfig({
  clearScreen: false,
  server: { port: 5173, strictPort: true },
  build: { target: "es2022", outDir: "dist", emptyOutDir: true },
});
