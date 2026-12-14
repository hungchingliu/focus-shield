import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "");
  const apiTarget = env.VITE_API_PROXY_TARGET || "http://localhost:8000";

  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/v1": apiTarget,
        "/health": apiTarget,
        "/ready": apiTarget,
        "/docs": apiTarget,
        "/redoc": apiTarget,
        "/openapi.json": apiTarget,
      },
    },
  };
});
