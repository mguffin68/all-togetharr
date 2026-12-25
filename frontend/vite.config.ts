import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { pwaServiceWorkerPlugin } from "./src/pwa/swPlugin";

export default defineConfig({
  plugins: [react(), tailwindcss(), pwaServiceWorkerPlugin()],
  build: {
    license: {
      fileName: "third-party-licenses.txt",
    },
  },
  server: {
    proxy: {
      "/api": {
        target: "http://localhost:8000",
      },
    },
  },
  test: {
    environment: "jsdom",
  },
});
