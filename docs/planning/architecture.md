# 核准架構與資料流

> 核准日期：2026-12-04。依據 `docs/planning/requirements.md`。標示「實測後定案」的項目由第一張 Ticket 驗證，備援方案已預先核准。

- 專案根目錄：`D:\workstationD\cheap-flight-alert\`
- Code Root：`cheap-flight-alert_code\`（Git；遠端為 GitHub 私人儲存庫）
- Data Root：
  - 正式資料：Cloudflare D1（雲端 SQLite）。
  - 本機：`cheap-flight-alert_data\`（不進 Git），只放本機開發用 D1 狀態（`databases/`）與試跑產生的信件（`temporary/outbox/`）。路徑由 `.env` 的 `PROJECT_DATA_ROOT` 提供。
- Output Root：不需要（系統不產出供下載的檔案）。
- Runtime Root：不需要。`.venv/`、`node_modules/` 屬可重建套件目錄，留在 Code Root 並列入 `.gitignore`。
- 正式 Log：需要（見「錯誤處理與 Log」）。
- 執行期不使用 AI：查價、比對、寄信全部由一般程式執行。

## 平台

| 部分 | 平台 | 說明 |
|---|---|---|
| 網站（前端＋API） | Cloudflare Worker（含靜態資源） | 一個 Worker 同時提供 React 網站與 `/api/*`；免費子網址 `*.workers.dev` |
| 資料庫 | Cloudflare D1 | Worker 以 binding 存取；查價程式以 Cloudflare D1 HTTP API 存取 |
| 查價、比對、寄彙整信 | GitHub Actions（私人儲存庫） | Python 程式，排程執行 |
| 寄信 | Gmail 小號 SMTP（應用程式密碼） | Worker 寄確認信／管理連結／登入信；查價程式寄彙整信與失敗通知 |

## 目錄與命名

```text
cheap-flight-alert_code/
├─ AGENTS.md
├─ CONTEXT.md
├─ frontend/                     # React + Vite + TypeScript
│  └─ src/
│     ├─ pages/                  # 訂閱頁、確認結果頁、管理訂閱頁、後台各頁
│     ├─ components/             # 國家城市勾選、多段日期行事曆、價格走勢圖等
│     ├─ api/                    # 呼叫 /api/* 的函式
│     └─ styles/
├─ backend/                      # Cloudflare Worker（TypeScript）
│  ├─ wrangler.toml
│  └─ src/
│     ├─ index.ts                # 路由入口：靜態資源與 /api/*
│     ├─ api/                    # 只處理輸入、呼叫 service、輸出
│     ├─ services/               # subscription_service、admin_auth_service、quota_service 等
│     ├─ repositories/           # D1 存取
│     └─ integrations/
│        └─ gmail_smtp_sender.ts
├─ execution/
│  └─ price_check/               # Python 3.12，GitHub Actions 執行
│     ├─ run_price_check.py      # 入口：--slot morning|evening、--dry-run
│     ├─ services/
│     │  ├─ route_planner.py           # 由訂閱條件算出需要查的單程航段
│     │  ├─ calendar_scanner.py        # 抓單程日期價格表
│     │  ├─ itinerary_composer.py      # 去程＋回程組合成來回行程
│     │  ├─ typical_price_calculator.py
│     │  ├─ candidate_selector.py
│     │  ├─ live_price_confirmer.py
│     │  ├─ subscription_matcher.py
│     │  ├─ digest_composer.py
│     │  └─ run_health_monitor.py      # 失敗計數與管理者通知
│     ├─ repositories/
│     │  └─ d1_http_repository.py
│     └─ integrations/
│        ├─ google_flights_client.py   # 包裝 fli（固定版本）
│        ├─ kiwi_mcp_client.py         # 直接呼叫 https://mcp.kiwi.com
│        └─ gmail_smtp_sender.py
├─ migrations/                   # D1 SQL 遷移（含初始目的地、出發地種子資料）
├─ tests/
│  ├─ price_check/               # pytest；fixtures/ 放錄好的 Google、Kiwi 回應
│  └─ backend/                   # vitest + Workers 測試環境（本機模擬 D1）
├─ scripts/
│  └─ smoke/                     # 手動執行的真實連線冒煙測試（Google、Kiwi、Gmail、D1）
├─ config/
│  └─ .env.example
├─ .github/workflows/
│  └─ price-check.yml
└─ docs/
```

## 資料與所有權

| 資料表 | 內容 | 寫入者 |
|---|---|---|
| `settings` | 預設便宜門檻、允許範圍、名額上限、邀請碼雜湊 | Worker（後台） |
| `origins` | 出發地選項：台北（TPE,TSA）、台中（RMQ）、高雄（KHH） | migrations |
| `destinations` | 國家、城市、機場代碼、啟用狀態、排序 | migrations 種子；Worker（後台） |
| `subscribers` | email、狀態（pending／active／disabled／unsubscribed）、管理 token 雜湊、門檻 %、價格上限、轉機偏好、天數範圍、隨時都行 | Worker |
| `subscriber_destinations`、`subscriber_origins`、`subscriber_date_ranges` | 訂閱條件明細 | Worker |
| `one_time_tokens` | 確認連結（24 小時）、後台登入連結（15 分鐘），只存雜湊，用過即失效 | Worker |
| `admin_sessions` | 後台登入狀態（7 天），只存雜湊 | Worker |
| `leg_calendars_latest` | 每個單程航段（出發機場群、抵達城市、轉機類別）最新一份價格表，整年價格打包成一筆 JSON | 查價程式 |
| `leg_calendars_daily` | 同上，每天保留一份作為歷史（走勢圖用） | 查價程式 |
| `confirmed_offers` | 即時確認過的行程：價格、一般價格、便宜 %、航空公司、票種、自行轉機、Google 連結、Kiwi 價格與連結、確認時間 | 查價程式 |
| `notifications` | 寄信紀錄：訂閱者、行程鍵、寄出價格、時間；兼作不重複寄的依據 | 查價程式 |
| `runs` | 每輪查價：時段、第幾次嘗試、狀態、使用的資料來源、統計數字 | 查價程式 |
| `run_events` | 正式 Log | 查價程式 |

- 價格表按航段打包成一筆，是為了守住 D1 免費寫入額度（約每天 10 萬筆）。
- 所有 token、邀請碼只存雜湊；email 在 Log 中遮罩。
- 規則數值（門檻範圍、名額）只存在 `settings` 一處，Worker 與查價程式都讀它。

## 資料流

### 訂閱

1. 前端送出邀請碼、email、條件 → `POST /api/subscriptions`。
2. Worker 驗證邀請碼與條件 → email 已是 active：寄管理連結；否則建立 pending 訂閱並寄確認信。回應訊息一律相同，不透露 email 是否已存在。
3. 點確認連結 → 名額未滿則改為 active；已滿則顯示「名額已滿」。pending 超過 24 小時失效。
4. 管理連結（每封信都有）→ 讀取、修改、取消訂閱。

### 每輪查價（台灣時間 9:17、19:17；UTC 01:17、11:17）

1. **整理航段**：讀 active 訂閱 → 展開為需要的單程航段（去程：出發機場群→城市；回程：城市→出發機場群），依轉機類別（直飛／最多 1 次轉機）分開。沒人需要的不查。
2. **掃描**：Google Flights（fli `search_dates`，單程）取得每日最低價 → 合併進 `leg_calendars_latest`，當天第一輪另存 `leg_calendars_daily`（合併後的整張表）。查詢之間間隔數秒。Ticket 10（2026-12-07 核准）起：近期 3 個月每輪掃、遠期（3–12 個月）每航段每週只在 morning 掃一次、無航班航段 7 天內不掃、新航段掃整年（`services/scan_planner.py`；見「對 Google 的請求量估算」）。`leg_calendars_latest.airports`／`far_scanned_at`（migration 0007）記錄掃描時的機場與遠期基線：Ticket 10 之前的表、機場清單已變更的表第一次遇到時不分時段重掃整年；遠期基線未建立、整年掃描沒載入超過 10%、或遠期嚴格超過 7 天未完整更新的表，在下一個 morning 補查。同一航段一天最多一次整年掃描，evening 只掃近期（首次建立、機場變更除外）。
3. **組合**：同航段群的去程＋回程，依訂閱者需要的天數組成來回行程（含「A 出 B 回」）。
4. **一般價格**：同一行程類型（出發地、目的地、回程地、轉機類別、天數）、同一出發月份的組合價格取中位數；少於 7 個日期不判斷。
5. **候選**：便宜 % ≥ 關注此行程的訂閱者中最低的門檻 → 依便宜程度排序，每輪最多 15 個、同一目的地城市最多 5 個（2026-12-07 核准，原為 100 個）。
6. **即時確認**：每個候選以 fli `search_flights` 查該組確切日期的來回票與兩張單程，取最低。仍查得到且仍符合門檻才保留，寫入 `confirmed_offers`。同時以 Kiwi 查同一行程作第二意見。Google 報價因錯誤失敗時由 Kiwi 接手確認（2026-12-07 核准；開口行程除外）。
7. **比對**：依每位訂閱者的門檻、上限、日期區間、天數、轉機、目的地、出發地篩選；排除已寄過且價格未再降 5% 的行程；確認當天已寄未滿 2 封。
8. **寄信**：每人一封彙整信，依便宜程度排序 → 寫 `notifications`。
9. **收尾**：寫 `runs`、`run_events`；清除 90 天前的 `run_events`。

- **重試**：每個時段另有 30 分鐘後的排程（UTC 01:47、11:47）；該時段已成功就直接結束。
- **失敗通知**：一個時段（含重試）失敗算一次；連續 2 個時段失敗，寄信通知管理者。
- **備援**：Google 掃描失敗或被擋時，該輪改由 Kiwi 掃描（實測後定案）。

### 後台

輸入管理者 email → `POST /api/admin/login-link`（只有與 `ADMIN_EMAIL` 相同時才寄，回應一律相同）→ 點連結建立 7 天 session（HttpOnly、Secure、SameSite=Strict cookie）→ 使用 7 項功能。

## 模組責任

- `frontend`：畫面與表單驗證提示；不含業務規則判斷。
- `backend/api`：解析請求、呼叫 service、回傳結果。
- `backend/services`：訂閱與確認、名額、邀請碼、管理連結、後台登入、後台資料查詢與修改。
- `backend/repositories`：D1 存取。
- `execution/price_check/services`：查價流程每一步各一個模組（見目錄）；判斷邏輯為純函式，不直接連網路或資料庫。
- `execution/price_check/integrations`：外部服務介接，每個服務一個檔案；更換資料來源只動這一層。
- `execution/price_check/repositories`：透過 D1 HTTP API 讀寫。

## 介面與 Schema

### 公開 API

| 方法與路徑 | 用途 |
|---|---|
| `GET /api/public/options` | 目的地、出發地、預設門檻、允許範圍、是否額滿 |
| `POST /api/subscriptions` | 建立訂閱或寄管理連結 |
| `GET /api/subscriptions/confirm?token=` | 確認訂閱 |
| `GET /api/manage?token=` | 讀取訂閱條件 |
| `PUT /api/manage?token=` | 修改訂閱條件 |
| `DELETE /api/manage?token=` | 取消訂閱 |

### 後台 API（需 session）

| 方法與路徑 | 用途 |
|---|---|
| `POST /api/admin/login-link`、`GET /api/admin/session?token=` | 登入 |
| `GET/PUT /api/admin/settings` | 門檻預設與範圍、名額上限 |
| `PUT /api/admin/invite-code` | 更換邀請碼 |
| `GET /api/admin/subscribers`、`POST /api/admin/subscribers/{id}/disable` | 訂閱者名單、停用 |
| `GET /api/admin/runs` | 查價狀態 |
| `GET/PUT /api/admin/destinations` | 國家與城市清單 |
| `GET /api/admin/notifications` | 寄信紀錄 |
| `GET /api/admin/price-trends` | 價格走勢 |

### 訂閱條件驗證規則（Worker 與前端一致）

- 至少 1 個目的地、1 個出發地。
- 日期：至少 1 段區間，或「隨時都行」；區間不得早於今天、不得超過 12 個月後。
- 天數：1 ≤ 最小值 ≤ 最大值 ≤ 30。
- 門檻：在 `settings` 允許範圍內；價格上限為正整數或空白。
- 同一 email 寄送確認信、管理連結、登入連結，5 分鐘內最多 1 封（防濫用寄信額度）。

### 行程鍵（不重複寄的依據）

`出發機場群|目的地城市|回程機場群|去程日期|回程日期|轉機類別`

### 信件種類

確認信、管理連結信、後台登入信、彙整信、失敗通知信。彙整信與管理連結信都帶「管理訂閱」與「取消訂閱」連結，並設 `List-Unsubscribe` 標頭。

## 整合與依賴

- fli（Python，固定版本）：`search_dates` 掃描、`search_flights` 即時確認。非官方接口，可能失效。
- Kiwi MCP（`https://mcp.kiwi.com`，免帳號）：Python 直接以 MCP 協定呼叫 `search-flight`。
- Gmail SMTP：查價程式用 Python `smtplib`；Worker 用 TCP socket 連 SMTP（實測後定案）。
- Cloudflare：Worker、D1、Wrangler（部署與遷移）。
- GitHub Actions：排程與執行查價程式。
- 前端：React、Vite、TypeScript，加上行事曆與圖表套件（實作時挑選）。
- 機密設定（由使用者自行貼入，不進程式碼）：
  - GitHub Secrets：`CF_ACCOUNT_ID`、`CF_D1_DATABASE_ID`、`CF_API_TOKEN`（只給 D1 權限）、`GMAIL_USER`、`GMAIL_APP_PASSWORD`、`ADMIN_EMAIL`、`SITE_BASE_URL`。
  - Cloudflare Worker Secrets：`GMAIL_USER`、`GMAIL_APP_PASSWORD`、`ADMIN_EMAIL`、`TOKEN_PEPPER`。

## 錯誤處理與 Log

- 正式 Log：需要
- 需要原因：有排程、長時間無人看守、多人使用網站。
- 共用 Logger：查價程式內單一 `run_event_logger`（Python 標準 `logging` 加自訂 handler）寫入 `run_events`；Worker 的錯誤只記在 Cloudflare 內建記錄，不另建正式 Log。
- Log 存放位置：D1 `run_events` 表。查價程式在雲端執行，每次結束環境即清空，無法使用本機 `<專案名稱>_data/logs/`；此為與 Milktea 本機 Log 結構的刻意差異。
- Log 檔案：不適用（資料表）。
- 格式與必要欄位：`timestamp`、`level`（INFO／WARNING／ERROR）、`event`、`source`、`message`，需要時加 `error_code`、`run_id`。
- 預估每日容量：數百筆。
- 磁碟預算：遠低於 D1 免費 5GB。
- 輪替條件：不輪替。
- 保存期限：90 天。
- 清理方式：每輪收尾時刪除 90 天前的紀錄。
- 敏感資料處理：email 遮罩（如 `le***@gmail.com`）；不記密碼、token、完整外部回應。
- 驗證方式：測試注入外部服務失敗，確認寫入對應 ERROR 事件，且連續 2 個時段失敗時產生管理者通知信。

## 相容與遷移

- 新專案，無既有資料。
- 資料庫結構以 `migrations/` 遞增管理（Wrangler D1 migrations）；不修改已套用的遷移檔。
- 回復：Worker 部署失敗時重新部署上一版；查價程式以 Git 版本回復。
- 更換資料來源只改 `integrations/`，其他模組不受影響。

## 測試接縫

- 查價程式：
  - 判斷邏輯（組合、一般價格、候選、比對、不重複、每日上限）為純函式，以 pytest 測試。
  - Google、Kiwi 介接以錄好的回應 fixtures 測試，不連網路。
  - `--dry-run`：完整跑流程，信件寫入 `<Data Root>/temporary/outbox/`，不寄出、不寫正式資料庫。
- Worker：vitest 搭配 Workers 測試環境與本機模擬 D1，測訂閱、確認、名額、邀請碼、管理連結、後台登入與權限。
- 前端：訂閱條件驗證函式以 vitest 測試；畫面以手動檢查。
- 真實連線：`scripts/smoke/` 各留一支手動冒煙測試（Google、Kiwi、Gmail、D1）。
- 測試不得寫入正式 D1，也不得寄信給真實訂閱者。

## 驗證邊界（交付順序）

1. 可行性實測：雲端 fli、Kiwi 直接呼叫、兩端 Gmail 寄信、GitHub 寫 D1、每輪耗時與每月分鐘數估算。
2. 資料庫結構與初始目的地、出發地。
3. 訂閱流程：網站表單、確認信、管理連結、名額、邀請碼。
4. 掃描與價格表儲存。
5. 一般價格、候選、即時確認。
6. 比對、彙整信、不重複、每日上限。
7. Kiwi 第二意見與備援掃描。
8. 排程、重試、失敗通知、正式 Log。
9. 後台 7 項功能。

## ADR

- `docs/adr/0001-cloudflare-and-github-actions.md`
- `docs/adr/0002-google-flights-via-fli-as-primary-source.md`
- `docs/adr/0003-one-way-calendar-composition.md`

## 未決事項（實測後定案，備援已核准）

| 實測項目 | 不成立時的備援 | 實測結果（Ticket 01） |
|---|---|---|
| GitHub Actions 能用 fli 查 Google Flights，不被擋 | 該輪掃描改由 Kiwi 執行 | **不成立（時好時壞）**，採備援「被擋的那輪改由 Kiwi 掃描」（Ticket 07 實作）。run 47306036832 跑兩次都被擋（`ErrorResponse`，IP 被限流，`SearchParseError: Priced 0 of 14 dates`）；run 47729495923、47730384289（2026-12-07）`search_dates` 與 `search_flights` 都取得價格，所以不能保證每輪可用。備援來源 Kiwi `search-flight` 在 run 47730384289 有回傳行程，成立。 |
| fli 能產生可直接開啟的 Google Flights 連結 | 改用 Kiwi 訂票連結，或以航線與日期組出 Google Flights 搜尋網址 | **成立**。run 47730384289 產生行程專屬 `booking?tfs=` 連結，HTTP 200；Coordinator 2026-12-07 用瀏覽器人工開啟，畫面顯示 TPE→NRT 12/28、NRT→TPE 1/2 的行程摘要與預訂選項。fli 被擋的那輪無法產生行程連結，改用已核准備援的航線＋日期搜尋網址。 |
| Worker 能以 TCP 連 Gmail SMTP 寄信 | Worker 寫入待寄清單並觸發 GitHub Actions 代寄（約延遲 1 分鐘） | **成立，不需代寄備援**。以正式部署驗證（Worker version 1eae4f4d，2026-12-07）：在正式網站送出訂閱後，09:40 在 ADMIN_EMAIL 收到 Worker 寄出的確認信；點確認後，D1 中的狀態為 active。 |
| 每月 GitHub Actions 用量 ≤ 2,000 分鐘 | 晚上時段只掃未來 3 個月 | **不成立**，採備援「evening 只掃未來 3 個月」後**成立**。run 47730384289 以 fli 量測：每輪 40 個航段、全年掃描約 2,698 分鐘／月；套用備援後約 1,985 分鐘。每輪航段數超過約 40 時仍會超額；Kiwi 備援輪的用量見下方「每月 GitHub Actions 用量估算」（Ticket 07 實測，Kiwi 只掃 3 個月）。 |
| Gmail 小號可產生應用程式密碼 | 退回架構階段重新決定寄信方式 | **成立**。管理者在手機開啟兩步驟驗證後成功產生，已設為 GitHub Secret 與 Worker Secret。Python smtplib 在 GitHub Actions（run 47729495923、47730384289）成功寄出，ADMIN_EMAIL 2026-12-07 09:31 收到「冒煙測試（Python smtplib）」。 |
| GitHub Actions 能透過 D1 HTTP API 讀寫 D1 | 未預先核准備援；不成立時回報 Coordinator | **成立**。run 47730384289 寫入後讀出一致，並刪除了測試資料。 |

## 對 Google 的請求量估算（Ticket 10，2026-12-07）

**儲存庫已改為公開，GitHub Actions 分鐘數不再是限制**（公開儲存庫的標準 runner 不計分鐘）；現在的限制是 Google 的限流。注意：公開儲存庫連續 60 天沒有任何更動時，GitHub 會自動停用排程 workflow，需要到 Actions 頁面手動重新啟用。下方「每月 GitHub Actions 用量估算」保留作歷史紀錄。

fli 0.11.1 的 `search_dates` 沒有日曆 API，**每個日期各抓一次搜尋頁＝1 個 Google 請求**（失敗時 fli 內部最多重試到 9 次，不計入下式）。設 `L`＝航段數、`Z`＝其中無航班的航段數、`N = L − Z`。掃描範圍含首尾兩天，日期數隨月份長度變動：近期 3 個月 90–93 個日期（下式取約 91）、整年 366–367 個（取約 366）、遠期約 273–277 個（取約 275）。`runs.stats_json.google_scan_dates` 是實際要求的日期數，會與下列數字有小幅差異（例如 2027-05-01 起算為 93＋367，「一次整年＋一次近期」58 個航段為 26,680）。

**以下數字都是情境估算，不是上限。**

```
修改前（每天，情境）＝ morning L × 366 ＋ evening L × 91
修改後（每天平均，穩定狀態情境）＝ 2 × N × 91（近期，morning＋evening）＋ N × 275 / 7（遠期，每航段每週一次）＋ Z × 366 / 7（無航班航段每 7 天重掃整年）
```

「穩定狀態」的前提：每天 morning、evening 各執行一次且都成功寫入價格表、沒有排程重試、所有航段都已建立（不在「未建立」狀態）、兩輪之間後台沒有改機場清單、Google 正常（整年掃描沒載入 ≤ 10%）。

| 58 個航段（情境估算） | 修改前 | 修改後（穩定狀態） | 減少 |
|---|---|---|---|
| 全部有航班（Z = 0） | 58×366 ＋ 58×91 ≈ 26,506 | 2×58×91 ＋ 58×275/7 ≈ 10,556 ＋ 2,279 ≈ 12,835 | 約 52% |
| 12 個無航班（Z = 12，例如 6 個城市沒有直飛，去回各 1） | 約 26,506 | 2×46×91 ＋ 46×275/7 ＋ 12×366/7 ≈ 8,372 ＋ 1,807 ＋ 627 ≈ 10,806 | 約 59% |

部署後第一輪：0007 之前寫入的表全部視為未建立，morning 或 evening 第一次遇到時 58 個航段都掃整年（約 21,228 個日期，與修改前的 morning 相當），之後才進入穩定狀態。

**部分載入失敗時（Review r2、r3）**：整年掃描沒載入的日期不超過要求的 10%（`scan_planner.MAX_UNLOADED_RATIO`）時算完成本週期，請求量同穩定狀態；超過 10% 時 `far_scanned_at` 設為 NULL（待補查），下一個 morning 補查。持續明顯被限流（每個 morning 每個航段都補查整年）的情境：

```
持續明顯被限流（每天，情境）≈ morning L × 366 ＋ evening L × 91 ≈ 58 × 457 ≈ 26,506   （與修改前同一情境相當）
```

這個情境要 evening 全部只掃近期才成立，前提是：所有航段都已建立、morning 已成功寫入價格表、兩輪之間後台沒有改機場清單、沒有排程重試。前提不成立時會更多，例如：

- morning 掃描後、寫入價格表前就整輪失敗，而航段仍是「未建立」：evening 也會掃整年；寫表前就失敗的 morning 重試輪也可能再掃一次整年（以每航段 366 個日期估算，一次約 21,228；整年含首尾為 367 天時約 21,286）。
- 兩輪之間後台改了某目的地的機場清單：該目的地的航段在 evening 掃整年（每個航段約 366）。
- morning 寫完價格表後才失敗（例如寄信失敗）的重試輪：多一次近期（58 × 91 ≈ 5,278，當天約 31,784）；evening 的重試同理。

修改前的重試輪則一律重掃（morning 整年、evening 3 個月）。r2（`7f6297f`）的作法（任何 1 個日期沒載入就不完成週期、且 evening 也補查）在持續被限流時約 `2 × L × 366 ≈ 42,456`，已修正。以上都是「要求的日期數」；fli 對每個沒載入的日期內部最多重試到 9 個 HTTP 請求，實際 HTTP 請求約 ≤ 日期數 ×（1 ＋ 8 × 失敗比例），修改前後同樣適用。

### 航段掃描狀態表（`services/scan_planner.py` 的 `state`／`scan_end`／`apply_scan`）

每個航段的狀態由 `leg_calendars_latest` 的一列推得；「當天第一個寫入的 morning」＝morning 且這一列的 `scanned_at`（台灣日期）早於今天，否則視為重試輪。

| 狀態 | 條件 | 當天第一個寫入的 morning | morning 重試輪、evening | Kiwi 備援輪 |
|---|---|---|---|---|
| 未建立 | 沒有列；或 `airports` 為 NULL（Ticket 10 之前寫入）／與目前機場清單不一致 | 整年，不沿用舊價格 | 整年，不沿用舊價格 | 3 個月 |
| 待補查 | `far_scanned_at` 為 NULL | 整年 | 近期 | 3 個月 |
| 無航班 | 價格表空、`source` google、`far_scanned_at` 有值；到期日＝`far_scanned_at` 的台灣日期＋7 | 到期前跳過；到期後整年 | 到期前跳過；到期後近期 | 3 個月 |
| 逾期 | `far_scanned_at` 距今嚴格超過 7 天 | 整年 | 近期 | 3 個月 |
| 新鮮 | 其餘 | 輪到遠期（航段鍵 CRC32）那天整年，否則近期 | 近期 | 3 個月 |

寫入後的 `far_scanned_at`（最終語意：最近一次 Google「大致完整」整年掃描的時間；NULL＝待補查）：

| 本輪 | 寫入後的 `far_scanned_at` | 下一輪的狀態 |
|---|---|---|
| Google 整年，沒載入 ≤ 10% 且不是「空表＋有日期沒載入」 | 本輪時間 | 新鮮（空表時為無航班，7 天後到期） |
| Google 整年，沒載入 > 10% | NULL | 待補查（下一個 morning 一定補查，不論舊基線多新） |
| 任何掃描，合併後是空表且有日期沒載入 | NULL | 待補查（不能當成無航班） |
| Google 近期（其餘） | 沿用舊值 | 舊值為 NULL：待補查。舊值有值：近期乾淨回空且整張表變空時為無航班，到期日仍以舊的 `far_scanned_at` 計（很久沒完整掃過的航段會在下一個 morning 補查）；否則新鮮或逾期 |
| Kiwi 備援輪（其餘） | 沿用舊值 | `source` 為 kiwi，永遠不會是無航班（即使整張表變空）：舊值為 NULL 時待補查，有值時新鮮或逾期 |

保證（`tests/price_check/test_scan_planner.py` 的狀態 × 時段 × 本輪結果表格測試，320 組）：Google 正常時，遠期距上次大致完整的整年掃描不超過 8 天（輪到那天的 morning 失敗時第 8 天補查）；本輪整年掃描沒完成時，下一個 morning 一定補查；同一航段一天最多一次整年掃描（寫表前就整輪失敗的重試輪除外）。Google 持續嚴重限流時每個 morning 都會補查。

另加即時確認：每輪最多 15 個候選 × 約 3–5 次 `search_flights`（不變）。實際每天的分布：morning 約 `N × 91 ＋ (當天輪到遠期的航段數) × 275`，evening 約 `N × 91`；新航段第一次（整年 366）與無航班航段的重試日會高一些。本機以 58 個航段（12 個無航班）模擬 21 天：morning 5,286–7,118（重試日 9,403–9,860）、evening 4,186。

**核對**：`runs.stats_json` 的 `google_scan_dates`（本輪向 Google 要求的日期數≈請求數，不含 fli 內部重試）、`google_scan_calls`（`scan` 呼叫次數）、`legs_near`（掃近期的航段數）、`legs_far`（同時掃遠期、即整年的航段數）、`legs_skipped_no_flight`（跳過的無航班航段數）：

```sql
SELECT slot_date, slot, json_extract(stats_json, '$.google_scan_dates') AS dates,
       json_extract(stats_json, '$.legs_far') AS far, json_extract(stats_json, '$.legs_skipped_no_flight') AS skipped
FROM runs WHERE status != 'skipped' ORDER BY id DESC LIMIT 14;
```

## 每月 GitHub Actions 用量估算（Ticket 06，歷史紀錄；儲存庫公開後不再是限制）

依 Ticket 05 實測（1 個航段對＝去回 2 個航段，一輪約 160–170 秒，含每次 fli 呼叫間隔 3 秒）拆解：

- 每航段掃描 `s` ≈ 55 秒：全年拆 4 次 `search_dates`（每次最多 93 天），fli 約 43 秒，加 4 次間隔 12 秒。
- 每個候選即時確認 `c` ≈ 14 秒：3 次 `search_flights`（來回＋兩張單程）約 5 秒，加 3 次間隔 9 秒。
- 每個 job 固定開銷 1 分鐘（checkout、`uv sync`）；GitHub 以 job 為單位無條件進位到分鐘計費。

```
一輪分鐘 R(L, C, r) = ceil(1 + (L × s × r + C × c) / 60)   L＝每輪航段數，C＝候選數（上限 15、每城市最多 5，2026-12-07 前為 100），r＝掃描月數 / 12
每月分鐘 = 31 × [ R(L, C, 1) + R(L, C, r_evening) + 2 ]  +  F × ( R(L, C, 1) − 1 )
```

`+ 2` 是兩次重試 job（該時段已成功時只花固定開銷），`F` 是每月主排程失敗後的完整重試次數（預留 4 次）。

| 情境（L 航段、C 候選） | 全年掃描 | evening 只掃 3 個月 | 每輪都是 Kiwi 備援（見下） |
|---|---|---|---|
| 2、5（Ticket 05 試跑規模） | 322 | 291 | 322 |
| 10、15 | 982 | 765 | 850 |
| 20、15 | 1,576 | 1,173 | 1,312 |
| 30、15 | 2,170 | 1,550 | 1,774 |
| 40、15 | 2,830 | 1,962 | 2,170 |
| 50、15 | 3,424 | 2,339 | 2,632 |
| 40、100（舊上限，對照） | 4,084 | 3,247 | 3,754 |

**決定：套用已核准備援「evening 只掃未來 3 個月」，固定生效**（試跑也一樣；Ticket 10 起常數為 `scan_planner.NEAR_SCAN_MONTHS = 3`，evening 只掃近期，但從未掃過的航段第一次也掃整年；價格表改為合併，evening 不再以 3 個月覆蓋整張表）。依據：Ticket 01 量測每輪 40 航段時全年掃描約 2,698 分鐘／月，已不成立；上表約 20 航段、50 候選的規模，全年掃描就超過 2,000 分鐘，套用後約 1,700 分鐘。evening 的組合、一般價格與候選只用這 3 個月的價格；`leg_calendars_latest` 在 evening 會被 3 個月的價格覆蓋，走勢圖用的 `leg_calendars_daily` 仍是當天第一輪（通常是 morning）的資料。

**候選上限（2026-12-07 管理者核准）**：即時確認是最大成本，每輪候選上限由 100 降為 15，且同一目的地城市最多 5 個（`candidate_selector.MAX_CANDIDATES`、`MAX_PER_CITY`）。100 個候選光確認就約 23 分鐘（300 次 Google 查詢）；15 個約 3.5 分鐘（45 次）。套用後 40 個航段（evening 只掃 3 個月）每月約 1,960 分鐘；超過約 40 個航段仍會超額。

**Kiwi 備援輪（Ticket 07，2026-12-07 管理者核准只掃 3 個月）**：Google 掃描失敗的輪次改由 Kiwi 掃描，不分時段只掃未來 3 個月（`run_price_check.KIWI_SCAN_MONTHS = 3`）。2026-12-07 本機實測：Kiwi 整年掃描每航段約 140 秒（53 次 `search-flight`，每次約 1.7 秒＋間隔 1 秒），3 個月 2 個航段 78 秒（含 Google 先失敗的時間），估每航段 `k` ≈ 40 秒；Google 報價失敗時由 Kiwi 接手確認，每個候選估 `c_k` ≈ 17 秒（Google 嘗試失敗＋一次 Kiwi 報價）。一輪分鐘 `R_k(L, C) = ceil(1 + (L × k + C × c_k) / 60)`；上表最後一欄假設整月每輪都是 Kiwi 備援（持續故障的最壞情況）。若 Kiwi 整年掃描，40 個航段一輪約 93 分鐘，持續故障時遠超過每月 2,000 分鐘，因此只掃 3 個月；代價是備援輪的一般價格與候選只落在這 3 個月內。

**剩餘風險**：Google 正常時航段數超過約 40 個、整月持續 Kiwi 備援時超過約 35 個，仍可能超額。實際用量以 `runs.stats_json`（`duration_s`、`legs`、`candidates`、`scan_months`、`source`）核對：

```sql
-- 每輪約＝程式耗時進位＋固定開銷 1 分鐘；skipped 列沒有 duration_s，每列另計 1 分鐘
SELECT substr(slot_date, 1, 7) AS month,
       sum(CASE WHEN status = 'skipped' THEN 1 ELSE CAST(json_extract(stats_json, '$.duration_s') / 60 AS INTEGER) + 2 END) AS approx_minutes
FROM runs GROUP BY month;
```
