# AGENTS.md

便宜機票通知網站（cheap-flight-alert）。需求、架構、規格見 `docs/planning/`、`docs/work/cheap-flight-alert/`、`CONTEXT.md`、`docs/adr/`。

## 目錄

- `frontend/`：React + Vite + TypeScript；`npm run build` 輸出 `frontend/dist`，由 Worker 靜態資源提供。
- `backend/`：Cloudflare Worker（`wrangler.toml`：D1 binding `DB`、靜態資源 binding `ASSETS`；只有 `/api/*` 進 Worker）。
- `migrations/`：Wrangler D1 migrations（`backend/wrangler.toml` 的 `migrations_dir`）。已套用的檔案不得修改，變更一律新增下一號檔案。
- `execution/price_check/`：查價程式（Python 3.12，GitHub Actions 執行），入口 `uv run python -m execution.price_check.run_price_check --slot morning|evening [--dry-run]`（不加 `--dry-run` 為正式執行：寫正式 D1、寄信，只在 GitHub Actions 執行）。
- `shared/`：前端與 Worker 共用的純 TypeScript（`subscription_validation.ts`：訂閱條件驗證，前端提示與 Worker 判定用同一份；`destination_validation.ts`：後台目的地單列驗證，Worker 儲存與前端「加入清單」共用）。不得 import 執行環境專屬模組。
- `tests/backend/`：Worker 的 vitest（`@cloudflare/vitest-plugin`，即改名後的 vitest-pool-workers；本機模擬 D1，寄信與時鐘由測試注入）；共用驗證函式的測試也在這裡。
- `tests/price_check/`：pytest；`fixtures/` 放錄好的 fli、Kiwi 回應（fli 為 `model_dump(mode="json")`，可用 `FlightResult.model_validate` 還原）。
- `scripts/smoke/`：真實連線冒煙測試與上線步驟（見 `scripts/smoke/README.md`）。
- `config/.env.example`：所有環境變數與機密名稱；複製成 Code Root 的 `.env`（不進 Git）。

## 指令

- Python：`uv sync`、`uv run pytest`（`requires-python >=3.12,<3.13`，fli 套件 `flights` 固定版本）。
- 前端：`cd frontend && npm ci && npm run build`。
- Worker：`cd backend && npm ci && npx tsc --noEmit && npm test && npx wrangler dev --persist-to "$PROJECT_DATA_ROOT/databases"`。
- 本機不寄信：`wrangler dev` 加 `--var MAIL_LOG_ONLY:1`，信件（含連結）只印到 console；`TOKEN_PEPPER` 可用 `--var TOKEN_PEPPER:<本機值>` 或 `.dev.vars`。正式環境不得設 `MAIL_LOG_ONLY`。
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
- `settings.invite_code`（`migrations/0005`，Ticket 08 核准後變更）：去除前後空白後的明文，只供後台 `GET /api/admin/invite-code` 顯示與複製；與雜湊由後台換碼或 `scripts/set_invite_code.py` 以同一陳述式寫入。訂閱驗證只用雜湊。

## Token 雜湊（Ticket 03 決定，04、06、08 沿用）

所有連結 token＝32 bytes 隨機值的 base64url（無 `=`，43 字元）；資料庫只存 `token_hash` ＝ 小寫 hex( SHA-256( token 的 UTF-8 ) )，**不使用 `TOKEN_PEPPER`**（256 bit 隨機值無法暴力反推，pepper 只用於低熵的邀請碼）。Worker 實作：`backend/src/services/token_crypto.ts`。Python 等價：`secrets.token_urlsafe(32)`、`hashlib.sha256(token.encode()).hexdigest()`。

- **管理連結**（長期有效）：表 `manage_tokens(token_hash, subscriber_id, created_at)`（`migrations/0003`）。一位訂閱者可有多個，永不過期，舊信連結持續有效；`subscribers.manage_token_hash`（0001）不使用、保持 NULL。
  - 網址：`<SITE_BASE_URL>/manage?token=<token>`；取消訂閱：同網址加 `&action=unsubscribe`。
  - Worker 寄管理連結信時產生新 token 並插入一列；**查價程式（06）每封彙整信也自行產生新 token，以 D1 HTTP API `INSERT INTO manage_tokens (token_hash, subscriber_id, created_at) VALUES (?, ?, ?)` 後放進信中**，不需 `TOKEN_PEPPER`、不存明文。
  - 驗證（04）：`SELECT subscriber_id FROM manage_tokens WHERE token_hash = ?`，找不到即無效。
- **一次性連結**：表 `one_time_tokens`，`purpose` 為 `confirm_subscription`（24 小時）或 `admin_login`（15 分鐘）；有效＝`used_at IS NULL AND expires_at > 現在`，使用後寫 `used_at`。確認連結網址：`<站台>/confirm?token=<token>`。

## 查價正式執行（Ticket 06 決定）

- 排程：`.github/workflows/price-check.yml`（UTC 01:17／11:17 主排程、01:47／11:47 重試；`concurrency` 全域一組 `price-check`＋`queue: max`：任何兩輪都不並行，避免同時讀到同一份寄信紀錄而重複寄或超過每日上限；等待中的執行最多排 100 個、不互相取代。GitHub 不保證排隊順序，所以不依順序辨識主排程／重試）。workflow 只決定 `--slot`；第幾次嘗試、是否略過、是否通知都由程式依 `runs` 判斷（`services/run_health_monitor.py`）。
- `runs`：每次執行一列，`attempt`＝同一 `slot_date`＋`slot` 已有的最大 attempt＋1；該時段已有 `success` 時寫一列 `skipped` 後結束。時段失敗＝有紀錄但沒有 `success`。第 2 次嘗試失敗、且上一個時段也失敗時寄失敗通知給 `ADMIN_EMAIL`。`source`＝本輪價格表實際來源：`start_run` 先寫 `google`，`finish_run` 改寫為實際來源（Google 掃描失敗改由 Kiwi 掃描時為 `kiwi`，Kiwi 也失敗時仍記 `kiwi`；Ticket 07）。`stats_json` 含 `duration_s`、`legs`、`candidates`、`offers`、`mail_sent`、`mail_failed`、`scan_months`（實際掃描範圍，Kiwi 備援輪為 3）、`quote_failed`、`source`、`kiwi_failed`（第二意見失敗）、`kiwi_confirmed`（Google 報價失敗、由 Kiwi 確認保留）、`kiwi_confirm_failed`（Google 與 Kiwi 都失敗或 Kiwi 無法接手）、`confirm_unavailable`；Ticket 10 起另有 Google 掃描計畫與請求量：`legs_near`（掃近期的航段數）、`legs_far`（同時掃遠期＝整年的航段數）、`legs_skipped_no_flight`、`google_scan_calls`（`scan` 呼叫次數，含失敗那次）、`google_scan_dates`（向 Google 要求的日期數≈請求數；Kiwi 備援輪仍是 Google 的計畫與已發出的量）。`scan_months` 改為組合範圍（morning 12、evening 與 Kiwi 備援輪 3）。
- 即時確認（Ticket 07，2026-12-07 核准）：每輪候選最多 15 個、同一目的地城市（city_code）最多 5 個，依便宜程度挑選，城市滿額時名額讓給其他城市（`candidate_selector.MAX_CANDIDATES`、`MAX_PER_CITY`）。Google 報價拋錯的候選由 Kiwi 接手確認（同一套門檻；價格、航空公司、轉機取自 Kiwi；`google_url` 為 NULL＝確認來源 Kiwi，信中標「確認來源：Kiwi」、只列 Kiwi 訂票連結）；開口行程不能由 Kiwi 接手、也沒有第二意見。有候選但全部都因錯誤確認不到時本輪 `failed`（error_code `confirm_unavailable`，試跑則拋錯）。Kiwi 備援掃描不分時段只掃 3 個月（`KIWI_SCAN_MONTHS`）。
- `run_events` 只經 `execution/price_check/run_event_logger.py` 寫入；訊息一律經 `redact`（email 遮罩、`token=` 值與機密值換成 `***`）；寫入失敗只印到 Actions 紀錄、不中止本輪。即時確認失敗每輪彙總成一筆 WARNING（`quote_failed`，訊息含「Google 即時確認失敗 N/M 個候選，其中 K 個改由 Kiwi 確認保留、X 個 Kiwi 也失敗或無法接手」）；Kiwi 第二意見失敗同樣每輪一筆（`kiwi_second_opinion_failed`，source `kiwi`）；Google 掃描失敗改由 Kiwi 掃描時記一筆 WARNING（`scan_fallback_kiwi`，source `google`）。掃描例外在呼叫邊界標 `source`（google／kiwi），不靠例外模組名。每輪收尾刪除 90 天前的紀錄。
- 寄信：`integrations/gmail_smtp_sender.py`（smtplib 465，同一輪共用一條連線）。寄信**前**以單一陳述式寫入整封信的 `notifications`（同一封共用 `digest_id`、`sent_at`），寄送失敗才刪除——同一行程鍵寧可少寄、不重寄；紀錄寫不進去就不寄。有任何一封寄送失敗，該輪記為 `failed`，重試時只補寄沒寄成的。
- 掃描排程（Ticket 10，2026-12-07 核准；`services/scan_planner.py`，常數 `NEAR_SCAN_MONTHS`、`FAR_SCAN_CYCLE_DAYS`、`NO_FLIGHT_RETRY_DAYS`、`MAX_UNLOADED_RATIO`）：近期 3 個月 morning／evening 每輪掃；遠期（3–12 個月）每航段每 7 天只在 morning 掃一次（航段鍵 CRC32 決定哪天，不可用內建 `hash()`）。不分時段掃整年只有兩種：從未建立（沒有列或 Ticket 10 之前寫入）與機場清單變更；其餘整年掃描（輪到遠期、`far_scanned_at` 為 NULL 或嚴格超過 7 天的補查、無航班到期重試）只在當天尚未寫入過的 morning，同一航段一天最多一次。整年掃描沒載入 ≤10% 算完成本週期（更新 `far_scanned_at`），>10% 下一個 morning 補查。價格表合併：掃描範圍內以新結果取代（沒價格的日期移除）、範圍外保留、過去日期清掉，`latest` 與當天第一輪 `daily` 都存合併後整張表。狀態（未建立／待補查／無航班／逾期／新鮮）與轉換見 `docs/planning/architecture.md`「航段掃描狀態表」，判斷在 `scan_planner.state`／`scan_end`，寫入在 `scan_planner.apply_scan`（純函式；改規則時一併更新 `test_scan_planner` 的狀態機表格測試）。無航班＝`leg_calendars_latest` 空表、`source = 'google'` 且 `far_scanned_at` 不為 NULL：Google 掃描有任何日期沒載入（`GoogleFlightsClient.last_scan_failed_dates > 0`，經 `CountingSearchDates` 覆寫 fli 私有 `_collect` 取得）時寫入的空表 `far_scanned_at` 一律 NULL；到期日＝`far_scanned_at` 的台灣日期＋7，之後第一個 morning 重試整年。整年掃描 >10% 未載入時 `far_scanned_at` 設為 NULL（待補查）。`latest.airports`（寫入時掃描的 "出發機場群>抵達機場群"）與 `latest.far_scanned_at`（最近一次 Google 大致完整掃完整年；NULL＝待補查）見 `migrations/0007`：`airports` 與目前機場清單不一致（NULL＝Ticket 10 之前寫入，或後台改了機場）時不沿用舊價格。掃描有日期沒載入時，範圍內沒拿到價格的舊日期保留。掃描失敗的輪次 `stats_json` 仍含掃描計數。`latest.source`＝最近一次寫入（近期範圍）的來源，範圍外的遠期日期可能來自較早的 Google 掃描。組合範圍：morning 合併後 12 個月，evening 與 Kiwi 備援輪 3 個月。請求量估算見 `docs/planning/architecture.md`「對 Google 的請求量估算」；儲存庫已公開，Actions 分鐘數不再是限制。

## 寄信頻率限制（Ticket 03 決定，08 沿用）

同一 email 的確認信、管理連結信、後台登入信合計 5 分鐘內最多 1 封：一律經 `backend/src/services/mail_rate_limit_service.ts` 的 `sendRateLimitedMail(db, sender, now, email, kind, prepare)` 寄出（`kind`：`confirm_subscription`／`manage_link`／`admin_login`）。它先在 `mail_send_log` 以單一陳述式佔位（5 分鐘內已有紀錄就回傳 false、不呼叫 `prepare`）；`prepare` 回傳 null 表示不寄（釋放佔位）；寄信失敗時刪除佔位並拋 `MailSendError`（訊息只含 SMTP 階段與狀態碼，不含 email、帳密、信件內容）。SMTP 以信件內容獲 250 為交付成功，之後的 QUIT 失敗不算失敗。彙整信、失敗通知信不受此限制。

## 訂閱行為補充（Ticket 03）

- `POST /api/subscriptions`：驗證失敗 400、邀請碼錯誤 403、額滿 409（不分 email，避免洩漏是否已訂閱）、寄信失敗 502；其餘（新訂閱、已 active、5 分鐘內重送、被停用）一律 202 同一訊息。
- 依寫入當下的狀態決定（與並行確認交錯也正確）：已 active 只寄管理連結信、不改條件；新 email／pending／unsubscribed 以最新條件寫成 pending 並寄確認信。日期區間段數不設上限。disabled（管理者停用）：不寄信、不改狀態。
- 確認時名額已滿：回應 409「名額已滿」且不消耗連結，24 小時內空出名額可再用。確認成功後該訂閱者所有確認連結失效。
- 站台網址取自請求的 origin（不另設 Secret 或 vars）。
- `GET /api/public/options` 回傳 `today`（台灣日期）與 `now`（伺服器 UTC 時間）；前端以 `now` 校正本機時鐘，每次繪製與送出都用 `shared` 的 `taiwanDate` 算當下的台灣日期。
