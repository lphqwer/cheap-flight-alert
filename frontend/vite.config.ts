import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// build 輸出 frontend/dist，由 backend/wrangler.toml 的 [assets] 提供
export default defineConfig({ plugins: [react()] });
