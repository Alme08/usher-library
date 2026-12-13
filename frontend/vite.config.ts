import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Vite configuration for the Usher Library frontend.
// Exposes the development server on port 5173 matching `FRONTEND_PORT`.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
  },
});
