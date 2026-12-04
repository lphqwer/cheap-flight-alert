# AGENTS.md

便宜機票通知網站（cheap-flight-alert）。需求、架構、規格見 `docs/planning/`、`docs/work/cheap-flight-alert/`、`CONTEXT.md`、`docs/adr/`。

## 目錄

- `frontend/`：React + Vite + TypeScript；`npm run build` 輸出 `frontend/dist`，由 Worker 靜態資源提供。
- `backend/`：Cloudflare Worker（`wrangler.toml`：D1 binding `DB`、靜態資源 binding `ASSETS`；只有 `/api/*` 進 Worker）。
- `migrations/`：Wrangler D1 migrations（`backend/wrangler.toml` 的 `migrations_dir`）。已套用的檔案不得修改，變更一律新增下一號檔案。
- `execution/price_check/`：查價程式（Python 3.12，GitHub Actions 執行），入口 `uv run python -m execution.price_check.run_price_check --slot morning|evening [--dry-run]`。
- `tests/price_check/`：pytest；`fixtures/` 放錄好的 fli、Kiwi 回應（fli 為 `model_dump(mode="json")`，可用 `FlightResult.model_validate` 還原）。
- `scripts/smoke/`：真實連線冒煙測試與上線步驟（見 `scripts/smoke/README.md`）。
- `config/.env.example`：所有環境變數與機密名稱；複製成 Code Root 的 `.env`（不進 Git）。

## 指令

- Python：`uv sync`、`uv run pytest`（`requires-python >=3.12,<3.13`，fli 套件 `flights` 固定版本）。
- 前端：`cd frontend && npm ci && npm run build`。
- Worker：`cd backend && npm ci && npx tsc --noEmit && npx wrangler dev --persist-to "$PROJECT_DATA_ROOT/databases"`。
- 本機 D1：`cd backend && npx wrangler d1 migrations apply cheap-flight-alert --local --persist-to "$PROJECT_DATA_ROOT/databases"`。

## 規則

- 不得寫入正式 D1、不得寄信給真實訂閱者；本機開發一律 `--local --persist-to "$PROJECT_DATA_ROOT/databases"`。
- 密碼、token、邀請碼、`TOKEN_PEPPER` 不得以明文進檔案或 Git；`.env`、`.dev.vars` 已在 `.gitignore`。
- Python 匯入路徑：`execution.price_check.services.<module>`、`.integrations.<module>`、`.repositories.<module>`；每層有 `__init__.py`。
- 時間欄位存 ISO-8601 UTC 文字（`2026-12-04T01:17:00Z`），日期存 `YYYY-MM-DD`；`slot_date`、`scan_date` 為台灣日期。

## 邀請碼雜湊

`settings.invite_code_hash` = 小寫 hex( HMAC-SHA256( key = `TOKEN_PEPPER` 的 UTF-8 位元組, message = 去除前後空白後的邀請碼 UTF-8 位元組 ) )，區分大小寫。

- 寫入：`scripts/set_invite_code.py`（Python `hmac`）；Worker 驗證／後台換碼以 WebCrypto `crypto.subtle` 的 `HMAC` + `SHA-256` 算出同一值後比對。
- 測試向量：pepper `test-pepper`、邀請碼 `"  test-invite "` → `43d67068c5aa8b56712b9e4d4044cf79d3cb668ce7c858b0db179cb157527562`（`tests/scripts/test_set_invite_code.py`）。
- `invite_code_hash` 為 NULL 表示尚未設定邀請碼，訂閱應一律拒絕。
