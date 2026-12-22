import { defineConfig } from "vite";

export default defineConfig({
  clearScreen: false,
  server: {
    port: 5173,
    strictPort: true,
    fs: {
      allow: ["../../.."]
    }
  },
  build: {
    target: ["es2022", "edge105"],
    outDir: "dist",
    emptyOutDir: true
  }
});
