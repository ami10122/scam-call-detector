import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

function readBackendPort(): number {
  const portFile = resolve(__dirname, "..", ".backend-port");
  try {
    const raw = readFileSync(portFile, "utf8").trim();
    const parsed = parseInt(raw, 10);
    if (Number.isFinite(parsed) && parsed > 0) return parsed;
  } catch {
    // file missing on first run — fall through to default
  }
  return 8000;
}

const backendPort = readBackendPort();
const backendHttp = `http://127.0.0.1:${backendPort}`;
const backendWs = `ws://127.0.0.1:${backendPort}`;

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/calls": backendHttp,
      "/alerts": backendHttp,
      "/caller": backendHttp,
      "/ws": {
        target: backendWs,
        ws: true,
      },
    },
  },
});
