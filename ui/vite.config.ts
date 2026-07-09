import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Build output goes into the Python package so `gatehouse ui` serves it
// directly and end users never run npm.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "../gatehouse/ui",
    emptyOutDir: true,
  },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8422",
      "/ws": { target: "ws://127.0.0.1:8422", ws: true },
    },
  },
});
