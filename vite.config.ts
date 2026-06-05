import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const devServerPort = Number.parseInt(process.env.VITE_DEV_SERVER_PORT || "5174", 10);

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: Number.isInteger(devServerPort) ? devServerPort : 5174,
    strictPort: true
  },
  build: {
    outDir: "dist-renderer",
    emptyOutDir: true
  }
});
