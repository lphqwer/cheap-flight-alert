import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// build 輸出 frontend/dist，由 backend/wrangler.toml 的 [assets] 提供
// 訂閱條件驗證與 Worker 共用 ../shared，開發伺服器需允許讀取上一層
export default defineConfig({ plugins: [react()], server: { fs: { allow: [".."] } } });
