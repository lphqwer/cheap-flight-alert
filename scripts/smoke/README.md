# 冒煙測試與上線步驟

每支冒煙測試最後一行印出 `結論：成立：…` 或 `結論：不成立：原因`（成立 exit 0，不成立 exit 1）。
指令都在 Code Root 執行，除非註明 `cd backend`。

## 冒煙測試一覽

| 實測項目 | 指令 | 需要的環境變數 |
|---|---|---|
| fli 查 Google Flights | `uv run python -m scripts.smoke.google_fli` | 無 |
| Google Flights 連結 | `uv run python -m scripts.smoke.google_link` | 無 |
| Kiwi MCP `search-flight` | `uv run python -m scripts.smoke.kiwi_mcp` | 無 |
| D1 HTTP API 寫入後讀出 | `uv run --env-file .env python -m scripts.smoke.d1_http` | `CF_ACCOUNT_ID`、`CF_D1_DATABASE_ID`、`CF_API_TOKEN` |
| Gmail（Python） | `uv run --env-file .env python -m scripts.smoke.gmail_python` | `GMAIL_USER`、`GMAIL_APP_PASSWORD`、`ADMIN_EMAIL` |
| Gmail（Worker TCP socket） | 見下方第 12 步 | Worker 端 `GMAIL_USER`、`GMAIL_APP_PASSWORD`、`ADMIN_EMAIL` |
| GitHub Actions 用量 | `uv run python -m scripts.smoke.actions_usage --legs 40` | 無 |

- `google_fli`、`kiwi_mcp` 加 `--save-fixtures tests/price_check/fixtures` 可更新錄好的回應。
- D1 冒煙每次建立並只刪除自己的專用表 `smoke_checks_<隨機值>`，不碰正式資料表，並行執行也不互刪。
- 本機結果只代表本機網路；Google 是否封鎖 GitHub Actions 必須看 `smoke` workflow 的結果。

## Coordinator／管理者要執行的步驟

需要帳號的步驟由管理者本人或 Coordinator 執行；機密一律在提示字元貼上，不寫進檔案或指令列。

1. 建立 GitHub 私人儲存庫並推送：`gh repo create cheap-flight-alert --private --source . --remote origin --push`
2. 安裝 Worker 工具並登入 Cloudflare：`cd backend && npm ci && npx wrangler login`
3. 建立正式 D1：`cd backend && npx wrangler d1 create cheap-flight-alert`，把輸出的 `database_id` 填入 `backend/wrangler.toml`（取代 `00000000-…` 佔位值）後 commit。
4. 套用 migrations 到正式 D1：`cd backend && npx wrangler d1 migrations apply cheap-flight-alert --remote`
5. 建置前端並部署 Worker：`(cd frontend && npm ci && npm run build) && (cd backend && npx wrangler deploy)`，開啟輸出的 `https://cheap-flight-alert.<子網域>.workers.dev` 確認佔位首頁。
6. 產生 `TOKEN_PEPPER` 並存進密碼管理器（第 7、8 步要用）：`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`
7. 設定 Worker Secrets（每個名稱各執行一次，依提示貼上值）：`cd backend && for s in GMAIL_USER GMAIL_APP_PASSWORD ADMIN_EMAIL TOKEN_PEPPER; do npx wrangler secret put $s; done`
8. 設定初始邀請碼（不回顯輸入，D1 只存雜湊）：`uv run python scripts/set_invite_code.py --remote`
9. 查詢正式 D1 驗收：`cd backend && npx wrangler d1 execute cheap-flight-alert --remote --command "SELECT (SELECT count(*) FROM origins) AS origins, (SELECT count(DISTINCT country_code) FROM destinations) AS countries, (SELECT count(*) FROM destinations) AS cities, (SELECT default_threshold_pct || '/' || threshold_min_pct || '-' || threshold_max_pct || '/' || subscriber_limit FROM settings) AS settings, (SELECT invite_code_hash IS NOT NULL FROM settings) AS invite_set"`
10. 建立 D1 專用 API token：Cloudflare Dashboard → My Profile → API Tokens → Create Custom Token，權限只給「Account → D1 → Edit」；Account ID 以 `cd backend && npx wrangler whoami` 查詢。
11. 設定 GitHub Secrets（每個名稱各執行一次，依提示貼上值）：`for s in CF_ACCOUNT_ID CF_D1_DATABASE_ID CF_API_TOKEN GMAIL_USER GMAIL_APP_PASSWORD ADMIN_EMAIL SITE_BASE_URL; do gh secret set $s; done`
12. 手動觸發 smoke workflow 並看結果：`gh workflow run smoke.yml -f legs=40 && sleep 5 && gh run watch $(gh run list --workflow smoke.yml --limit 1 --json databaseId -q '.[0].databaseId') && gh run view --log $(gh run list --workflow smoke.yml --limit 1 --json databaseId -q '.[0].databaseId') | grep 結論`
13. Worker SMTP 冒煙（在 Cloudflare 邊緣執行，不部署）：先以不回顯方式輸入機密 `read -rp "GMAIL_USER: " GMAIL_USER; read -rsp "GMAIL_APP_PASSWORD: " GMAIL_APP_PASSWORD; echo; read -rp "ADMIN_EMAIL: " ADMIN_EMAIL`，再執行 `cd backend && env -i PATH="$PATH" HOME="$HOME" CLOUDFLARE_INCLUDE_PROCESS_ENV=true GMAIL_USER="$GMAIL_USER" GMAIL_APP_PASSWORD="$GMAIL_APP_PASSWORD" ADMIN_EMAIL="$ADMIN_EMAIL" npx wrangler dev -c ../scripts/smoke/worker_smtp/wrangler.toml --remote --port 8788`，另開終端機 `curl -X POST http://127.0.0.1:8788`。
14. 把每項結論寫回 `docs/planning/architecture.md`「未決事項」表（成立，或不成立時採用的已核准備援）。
15. 正式查價（Ticket 06）上線確認：推送後 `price-check` workflow 會依排程自動執行。先手動跑一次並看結果：`gh workflow run price-check.yml -f slot=morning`，再查 `cd backend && npx wrangler d1 execute cheap-flight-alert --remote --command "SELECT id, slot, slot_date, attempt, status, stats_json FROM runs ORDER BY id DESC LIMIT 5"`。同一時段再觸發一次應寫入 `skipped`。注意：手動執行會寄真實彙整信給符合條件的 active 訂閱者，也算當天該時段的一次嘗試（成功後，當天該時段的排程會直接結束）。

## 本機開發（不需帳號）

- 安裝：`uv sync && (cd frontend && npm ci) && (cd backend && npm ci)`；`.env` 由 `config/.env.example` 複製，至少填 `PROJECT_DATA_ROOT`。
- 本機 D1 套用 migrations：`set -a; . ./.env; set +a; cd backend && npx wrangler d1 migrations apply cheap-flight-alert --local --persist-to "$PROJECT_DATA_ROOT/databases"`
- 本機邀請碼：`uv run --env-file .env python scripts/set_invite_code.py --local`
- 本機 Worker：`(cd frontend && npm run build) && set -a && . ./.env && set +a && cd backend && npx wrangler dev --persist-to "$PROJECT_DATA_ROOT/databases"`
