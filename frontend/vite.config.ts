import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const VENDOR_REACT_PKGS = new Set(["react", "react-dom", "react-router", "scheduler"]);
const VENDOR_KONVA_PKGS = new Set(["konva", "react-konva"]);
const VENDOR_MOTION_PKGS = new Set(["motion", "motion-dom", "motion-utils"]);
const VENDOR_QUERY_PKGS = new Set([
  "@tanstack/react-query",
  "@tanstack/query-core",
  "zustand",
  "i18next",
  "react-i18next",
]);

function extractPackageName(id: string): string | null {
  const normalized = id.replaceAll("\\", "/");
  const marker = "/node_modules/";
  const lastIdx = normalized.lastIndexOf(marker);
  if (lastIdx === -1) return null;
  const rest = normalized.slice(lastIdx + marker.length);
  const parts = rest.split("/");
  if (parts[0]?.startsWith("@") && parts[1]) {
    return `${parts[0]}/${parts[1]}`;
  }
  return parts[0] ?? null;
}

const apiProxy = {
  "/api": {
    target: "http://127.0.0.1:8000",
    changeOrigin: true,
  },
  "/mcp": {
    target: "http://127.0.0.1:8000",
    changeOrigin: true,
  },
};

export default defineConfig({
  plugins: [react(), tailwindcss()],
  optimizeDeps: {
    exclude: ["onnxruntime-web"],
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
    exclude: ["e2e/**", "**/node_modules/**", "**/dist/**"],
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          const pkg = extractPackageName(id);
          if (!pkg) return undefined;
          if (pkg === "onnxruntime-web") return undefined;
          if (VENDOR_REACT_PKGS.has(pkg)) return "vendor-react";
          if (VENDOR_KONVA_PKGS.has(pkg)) return "vendor-konva";
          if (VENDOR_MOTION_PKGS.has(pkg)) return "vendor-motion";
          if (VENDOR_QUERY_PKGS.has(pkg)) return "vendor-query";
          return undefined;
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: apiProxy,
  },
  preview: {
    port: 5173,
    strictPort: true,
    proxy: apiProxy,
  },
});
