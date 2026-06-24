import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Dev: proxy /api to the public leaderboard app (harness leaderboard-serve, default :8100).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5273,
    proxy: {
      "/api": "http://127.0.0.1:8100",
    },
  },
  build: {
    outDir: "dist",
  },
});
