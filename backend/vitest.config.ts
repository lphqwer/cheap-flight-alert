import { cloudflareTest, readD1Migrations } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

// 測試只用本機模擬 D1（remoteBindings: false），不連正式資料庫；寄信由測試注入假的 sender
export default defineConfig(async () => ({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.toml" },
      remoteBindings: false,
      miniflare: {
        bindings: {
          TEST_MIGRATIONS: await readD1Migrations("../migrations"),
          TOKEN_PEPPER: "test-pepper",
          GMAIL_USER: "sender@example.com",
          GMAIL_APP_PASSWORD: "unused-in-tests",
          ADMIN_EMAIL: "admin@example.com",
        },
      },
    }),
  ],
  test: { dir: "../tests/backend", setupFiles: ["../tests/backend/setup.ts"] },
}));
