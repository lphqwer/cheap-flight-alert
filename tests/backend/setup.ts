import { applyD1Migrations, env } from "cloudflare:test";

// 每個測試檔都從 migrations 建立乾淨的本機模擬 D1
await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
