# 便宜機票通知網站（cheap-flight-alert）第一版規格

> 來源：`docs/planning/requirements.md`、`docs/planning/architecture.md`、`CONTEXT.md`、ADR 0001–0003（皆於 2026-12-04 核准）。

## 問題

便宜機票出現時，管理者和朋友很難及時發現；手動刷票太花時間。日曆或比價網站上看似便宜的價格常已過期，點進去才發現早就沒了。

## 目標

建立一個只給認識的人使用（含管理者最多 50 人）的網站：訂閱者設定想去的地方與有空的日期，系統每天兩次自動查價，找到明顯比一般價格便宜、且寄信前即時確認仍查得到的來回行程時，寄 email 彙整信並附訂票連結。管理者電腦關機時照常運作，每月成本 0 元，執行期不使用 AI。

## User Stories

1. 身為訂閱者，我希望輸入邀請碼與 email，勾選國家（可展開到城市）、出發機場、日期區間、天數、轉機偏好、便宜門檻與價格上限，以便只收到符合我條件的通知。
2. 身為訂閱者，我希望點確認信後訂閱才生效，以便別人無法用我的 email 訂閱。
3. 身為訂閱者，我希望信中只出現寄信前即時確認過的行程，並寫出一般價格、便宜百分比與確認時間，以便不懂行情也能判斷值不值得訂。
4. 身為訂閱者，我希望同一行程不重複收到、一天最多 2 封，以便信箱不被塞爆。
5. 身為訂閱者，我希望透過信中連結修改條件或取消訂閱，不需要帳號密碼。
6. 身為管理者，我希望用邀請碼與名額上限控制誰能訂閱，以便只有認識的人使用並守住免費寄信額度。
7. 身為管理者，我希望在後台調整預設門檻、門檻範圍、名額上限、邀請碼與目的地清單，並查看訂閱者、寄信紀錄、查價狀態與價格走勢，以便不改程式就能管理網站。
8. 身為管理者，我希望查價連續失敗時收到通知，以便資料來源失效時盡快處理。
9. 身為管理者，我希望電腦關機時系統照常運作，且每月不花錢。

## 需求與行為

### 訂閱

- 訂閱表單欄位：
  - 邀請碼（必填，需正確）。
  - email（必填）。
  - 目的地：國家可複選；勾國家＝該國全部啟用城市；可展開只勾特定城市。選項來自 `destinations`。
  - 出發地：台北（TPE、TSA）、台中（RMQ）、高雄（KHH），可複選。勾兩個以上時，也找「A 出 B 回」。
  - 日期：一段或多段區間，或「隨時都行」（＝未來 12 個月）。去程與回程都須落在同一區間內。
  - 天數範圍：最小值與最大值。
  - 轉機類別：「直飛」（預設）或「最多 1 次轉機」（含直飛）。
  - 便宜門檻：預設值與允許範圍取自 `settings`（初始 20%、10%–60%）。
  - 價格上限：選填，新台幣正整數。
- 驗證規則（前端提示與 Worker 判定一致）：
  - 至少 1 個目的地、1 個出發地。
  - 至少 1 段日期區間或「隨時都行」；區間不早於今天、不超過 12 個月後。
  - 1 ≤ 天數最小值 ≤ 最大值 ≤ 30。
  - 門檻在允許範圍內；上限為正整數或空白。
- 送出後的行為：
  - 邀請碼錯誤：拒絕。
  - email 已是有效訂閱者：寄管理連結，不建立重複訂閱。
  - 其他：建立 pending 訂閱並寄確認信。
  - 以上情況（邀請碼錯誤除外）回應訊息一律相同，不透露 email 是否已存在。
- 確認連結 24 小時內有效、只能用一次。點擊時名額未滿 → 改為 active；已滿 → 顯示「名額已滿」。
- 名額只計算 active 訂閱者；pending 超過 24 小時失效，不佔名額。額滿時訂閱頁顯示「名額已滿」且不接受送出。
- 同一 email 的確認信、管理連結信、後台登入信，5 分鐘內最多寄 1 封。

### 管理訂閱

- 每位訂閱者有一個長期有效的管理連結（token 只存雜湊），出現在每封彙整信與管理連結信中。
- 透過管理連結可讀取、修改訂閱條件或取消訂閱；取消後狀態為 unsubscribed，空出名額。

### 查價

- 時段：台灣時間 9:17（morning）、19:17（evening），即 UTC 01:17、11:17。每個時段在 30 分鐘後（UTC 01:47、11:47）有一次重試；該時段已成功則重試直接結束。
- 每輪步驟：
  1. 整理航段：由 active 訂閱展開需要的航段（去程：出發機場群→城市；回程：城市→出發機場群），依轉機類別分開。沒人需要的航段不查。
  2. 掃描：以 Google Flights（fli `search_dates`，單程）取得每個航段未來 12 個月每天的最低價，寫入最新價格表；當天第一輪另存每日歷史。查詢之間間隔數秒。
  3. 組合：依訂閱者需要的天數，把去程與回程組成來回行程（含 A 出 B 回）。
  4. 一般價格：同一行程類型（出發地、目的地、回程地、轉機類別、天數）、同一出發月份的組合價格取中位數；少於 7 個日期有價格時，該月份不判斷。
  5. 候選：便宜 % ≥ 關注此行程類型的訂閱者中最低的門檻者，依便宜程度排序，每輪最多 100 個。
  6. 即時確認：以 fli `search_flights` 查該組確切日期的來回票與兩張單程，取最低價。仍查得到且仍符合門檻才保留；記錄確認時間、航空公司、票種、Google Flights 連結。同時以 Kiwi 查同一行程作為第二意見，記錄 Kiwi 價格、連結與是否為自行轉機。
  7. 比對：對每位訂閱者篩選——便宜 % ≥ 其門檻；有上限時價格 ≤ 上限；去回日期在其日期區間內；天數、轉機類別、目的地、出發地符合；排除已寄過且新價格未比上次寄出價格再低 5% 以上的行程（依行程鍵）；當天已寄 2 封者不再寄。
  8. 寄信：每位訂閱者一封彙整信，依便宜程度排序。
  9. 收尾：記錄本輪結果與正式 Log；刪除 90 天前的 Log。
- 備援：Google 掃描失敗或被擋時，該輪改由 Kiwi 掃描（實測後定案）。
- 失敗通知：一個時段（含重試）仍失敗算一次；連續 2 個時段失敗，寄信通知管理者。

### 彙整信內容

每個行程列出：去程與回程日期、航空公司、直飛或轉機、價格、一般價格、便宜百分比、Google Flights 連結、確認時間；Kiwi 有結果時附 Kiwi 價格與訂票連結；票種為兩張單程時註明；自行轉機加註警告；廉航提醒可能不含托運行李；提醒「價格與座位以訂票頁為準」。信件底部有「管理訂閱」與「取消訂閱」連結，並設 `List-Unsubscribe` 標頭。

### 後台

- 登入：輸入 email → 只有與 `ADMIN_EMAIL` 相同時才寄登入連結（回應一律相同）→ 連結 15 分鐘有效、只能用一次 → 建立 7 天 session（HttpOnly、Secure、SameSite=Strict cookie）。
- 功能：
  1. 調整預設門檻、允許範圍、名額上限。
  2. 顯示目前邀請碼並可一鍵複製；更換邀請碼（不影響已訂閱者）。
  3. 訂閱者名單（顯示目前人數／上限）、停用訂閱者。
  4. 查價狀態：最後一次成功時間、各時段結果。
  5. 編輯國家與城市清單（含啟用狀態）。
  6. 寄信紀錄。
  7. 各航線的價格走勢圖（取自每日歷史價格表）。

## 實作決策

### 資料與所有權

| 資料表 | 寫入者 | 說明 |
|---|---|---|
| `settings` | Worker（後台） | 預設門檻、允許範圍、名額上限、邀請碼雜湊（訂閱時驗證用）與邀請碼明文（只供登入後的後台顯示與複製）；規則數值只存這一處 |
| `origins` | migrations | 台北（TPE,TSA）、台中（RMQ）、高雄（KHH） |
| `destinations` | migrations 種子；Worker（後台） | 國家、城市、機場代碼、啟用、排序 |
| `subscribers` | Worker | email、狀態（pending／active／disabled／unsubscribed）、管理 token 雜湊、門檻、上限、轉機類別、天數範圍、隨時都行 |
| `subscriber_destinations`、`subscriber_origins`、`subscriber_date_ranges` | Worker | 訂閱條件明細 |
| `one_time_tokens` | Worker | 確認連結、後台登入連結；只存雜湊，用過即失效 |
| `admin_sessions` | Worker | 後台 session；只存雜湊 |
| `leg_calendars_latest` | 查價程式 | 每航段、轉機類別一筆，整年價格打包為 JSON |
| `leg_calendars_daily` | 查價程式 | 每日歷史，走勢圖用 |
| `confirmed_offers` | 查價程式 | 即時確認的行程 |
| `notifications` | 查價程式 | 寄信紀錄，兼不重複寄依據 |
| `runs` | 查價程式 | 每輪時段、嘗試次數、狀態、資料來源、統計 |
| `run_events` | 查價程式 | 正式 Log |

- 價格表按航段打包成一筆，以守住 D1 免費寫入額度（ADR 0003、ADR 0001）。
- 初始目的地種子資料即需求中的「初始城市清單」。

### 模組責任與公開介面

- `frontend`（React、Vite、TypeScript）：訂閱頁、確認結果頁、管理訂閱頁、後台各頁；國家城市勾選、多段日期行事曆、價格走勢圖元件。不含業務規則判定。
- `backend`（Cloudflare Worker，TypeScript）：同時提供靜態網站與 `/api/*`。
  - `api`：解析輸入、呼叫 service、回傳。
  - `services`：訂閱與確認、名額、邀請碼、管理連結、寄信頻率限制、後台登入與後台資料。
  - `repositories`：D1 存取。
  - `integrations`：`gmail_smtp_sender`。
- `execution/price_check`（Python 3.12）：入口 `run_price_check`（參數 `--slot morning|evening`、`--dry-run`）。
  - services：`route_planner`、`calendar_scanner`、`itinerary_composer`、`typical_price_calculator`、`candidate_selector`、`live_price_confirmer`、`subscription_matcher`、`digest_composer`、`run_health_monitor`。判斷邏輯為純函式，不直接連網路或資料庫。
  - integrations：`google_flights_client`（包裝固定版本 fli）、`kiwi_mcp_client`（直接以 MCP 呼叫 `https://mcp.kiwi.com` 的 `search-flight`）、`gmail_smtp_sender`。
  - repositories：`d1_http_repository`（Cloudflare D1 HTTP API）。
  - `run_event_logger`：唯一寫入 `run_events` 的入口。

### Schema、API contract 與系統互動

公開 API：

| 方法與路徑 | 用途 |
|---|---|
| `GET /api/public/options` | 目的地、出發地、預設門檻、允許範圍、是否額滿 |
| `POST /api/subscriptions` | 建立訂閱或寄管理連結 |
| `GET /api/subscriptions/confirm?token=` | 確認訂閱 |
| `GET /api/manage?token=` | 讀取訂閱條件 |
| `PUT /api/manage?token=` | 修改訂閱條件 |
| `DELETE /api/manage?token=` | 取消訂閱 |

後台 API（需 session）：

| 方法與路徑 | 用途 |
|---|---|
| `POST /api/admin/login-link`、`GET /api/admin/session?token=` | 登入 |
| `GET/PUT /api/admin/settings` | 門檻預設與範圍、名額上限 |
| `GET/PUT /api/admin/invite-code` | 讀取目前邀請碼（供複製）、更換邀請碼 |
| `GET /api/admin/subscribers`、`POST /api/admin/subscribers/{id}/disable` | 名單、停用 |
| `GET /api/admin/runs` | 查價狀態 |
| `GET/PUT /api/admin/destinations` | 國家與城市清單 |
| `GET /api/admin/notifications` | 寄信紀錄 |
| `GET /api/admin/price-trends` | 價格走勢 |

- 行程鍵：`出發機場群|目的地城市|回程機場群|去程日期|回程日期|轉機類別`。
- 信件種類：確認信、管理連結信、後台登入信、彙整信、失敗通知信。
- 排程：GitHub Actions workflow `price-check`，cron UTC 01:17、11:17（主排程）與 01:47、11:47（重試）。
- 機密設定由管理者自行設定，不進程式碼：
  - GitHub Secrets：`CF_ACCOUNT_ID`、`CF_D1_DATABASE_ID`、`CF_API_TOKEN`（僅 D1 權限）、`GMAIL_USER`、`GMAIL_APP_PASSWORD`、`ADMIN_EMAIL`、`SITE_BASE_URL`。
  - Worker Secrets：`GMAIL_USER`、`GMAIL_APP_PASSWORD`、`ADMIN_EMAIL`、`TOKEN_PEPPER`。

### 正式 Log

- 寫入 D1 `run_events`；欄位 `timestamp`、`level`（INFO／WARNING／ERROR）、`event`、`source`、`message`，需要時加 `error_code`、`run_id`。
- 記錄：每輪開始、成功、失敗；外部服務（Google、Kiwi、Gmail、D1）失敗；寄信失敗。
- email 遮罩（如 `le***@gmail.com`）；不記密碼、token、完整外部回應。
- 保留 90 天，每輪收尾清除。Worker 錯誤只留在 Cloudflare 內建記錄。
- 不使用本機 `<專案名稱>_data/logs/`：查價程式在雲端執行，環境每次清空。

### 相容、遷移與技術限制

- 新專案；D1 結構以 `migrations/` 遞增管理，不修改已套用的遷移檔。
- 回復：Worker 重新部署上一版；查價程式以 Git 版本回復。
- 更換資料來源只改 `execution/price_check/integrations`。
- 免費額度限制：GitHub Actions 私人儲存庫每月 2,000 分鐘；D1 每日寫入筆數有限；Gmail 每日寄信上限。
- 本機 Data Root `cheap-flight-alert_data\`：本機開發 D1 狀態（`databases/`）、試跑信件（`temporary/outbox/`）；路徑由 `PROJECT_DATA_ROOT` 提供。
- 實測後定案項目與已核准備援：

| 實測項目 | 不成立時的備援 |
|---|---|
| GitHub Actions 能用 fli 查 Google Flights 不被擋 | 該輪掃描改由 Kiwi 執行 |
| fli 能產生可直接開啟的 Google Flights 連結 | 改用 Kiwi 訂票連結，或以航線與日期組出 Google Flights 搜尋網址 |
| Worker 能以 TCP 連 Gmail SMTP 寄信 | Worker 寫入待寄清單並觸發 GitHub Actions 代寄（約延遲 1 分鐘） |
| 每月 GitHub Actions 用量 ≤ 2,000 分鐘 | evening 時段只掃未來 3 個月 |
| Gmail 小號可產生應用程式密碼 | 退回架構階段重新決定寄信方式 |

## 驗收條件

1. 以正確邀請碼與 email 訂閱，收到確認信；點擊後狀態為 active。錯誤邀請碼被拒絕；未確認的訂閱不會收到彙整信，24 小時後確認連結失效。
2. 違反驗證規則的訂閱條件被拒絕，並顯示原因。
3. 已訂閱的 email 再次訂閱，只收到管理連結信，資料庫沒有重複訂閱者；回應訊息與新訂閱相同。
4. 同一 email 5 分鐘內重複觸發寄信，只寄出 1 封。
5. 透過管理連結可修改條件與取消訂閱；取消後不再收到彙整信，名額減少 1。
6. active 訂閱者達名額上限時，訂閱頁顯示「名額已滿」，確認連結也回應「名額已滿」。
7. 管理者電腦關機時，系統於台灣時間 9:17 與 19:17 前後自動查價；只查有人訂閱的航段。
8. 某國家第一次被勾選後，下一輪查價即可產生一般價格與候選，不需等待歷史累積。
9. 某月份少於 7 個日期有價格時，該月份不產生候選。
10. 價格表看似便宜、但即時確認查不到或價格已不符的行程，不會寄出。
11. 符合條件的訂閱者在當輪查價後收到一封彙整信，內容包含「彙整信內容」所列全部項目，連結可開啟。
12. 同一行程鍵已寄過時不再寄出，除非新價格比上次寄出價格低 5% 以上；同一訂閱者一天最多收到 2 封彙整信（含重試輪次）。
13. 主排程失敗時，30 分鐘後自動重試；連續 2 個時段失敗時，管理者收到失敗通知信。
14. 每輪查價在 `runs` 與 `run_events` 留下紀錄；`run_events` 中 email 已遮罩，不含密碼或 token；90 天前的紀錄被清除。
15. 後台只能透過寄到 `ADMIN_EMAIL` 的登入連結進入；連結 15 分鐘後或使用過後失效；7 項功能皆可使用。
16. 更換邀請碼後，舊碼無法訂閱，已訂閱者不受影響。
17. `--dry-run` 跑完整流程時，信件寫入 `temporary/outbox/`，沒有寄出任何信，也沒有寫入正式資料庫。
18. 每月花費 0 元。

## 測試決策

- 公開行為：
  - Worker API 的輸入輸出與狀態變化（訂閱、確認、名額、邀請碼、管理連結、寄信頻率限制、後台登入與權限）。
  - 查價流程每一步的輸入輸出：航段展開、組合、一般價格、候選、比對、不重複、每日上限、彙整信內容。
- 測試接縫：
  - 查價程式判斷邏輯為純函式，以 pytest 測試。
  - Google、Kiwi 介接以錄好的回應 fixtures 測試，不連網路。
  - `--dry-run` 作為端對端接縫。
  - Worker 以 vitest 搭配 Workers 測試環境與本機模擬 D1。
  - 前端只測訂閱條件驗證函式；畫面手動檢查。
  - 真實連線以 `scripts/smoke/` 手動冒煙測試（Google、Kiwi、Gmail、D1）。
- 既有測試模式：新專案，無既有模式；依上述接縫建立。
- 不應耦合的實作細節：fli 與 Kiwi 回應的內部欄位只在 integrations 層出現；測試不依賴資料表以外的 D1 內部行為、SMTP 傳輸細節或前端元件內部結構。
- 測試不得寫入正式 D1，也不得寄信給真實訂閱者。

## 不在範圍內

- Telegram、LINE、瀏覽器通知。
- 監控航空公司促銷公告。
- 自動訂票或付款。
- 單程票需求。
- 多人或兒童票價；商務艙以上艙等。
- 多國語言介面。
- 付費資料來源或付費服務。
- Trip.com（ADR 0002）。
- 執行期使用 AI。

## 補充

- 第一張實作工作必須先完成「實測後定案項目」的驗證，並依結果套用已核准備援。
- 註冊 Gmail 小號、GitHub、Cloudflare 帳號，以及貼上所有機密設定，由管理者本人完成。
- 相關 ADR：0001（平台）、0002（資料來源）、0003（單程價格表組合）。
- 核准後變更（2026-12-04，管理者要求）：邀請碼由 Coordinator 以隨機字串設定，後台需顯示目前邀請碼並可一鍵複製。因此 `settings` 除雜湊外另存一份明文，只能經後台 session 讀取；訂閱時仍以雜湊驗證。取捨：資料庫外洩時邀請碼也會外洩，邀請碼只控制誰能訂閱、不保護個人資料，且可隨時在後台更換。
- 核准後變更（2026-12-07，管理者核准，規格例外）：A 出 B 回（開口行程）的即時確認只比較兩張單程，不比整張票。原因：固定版本 fli 0.11.1 不支援 multi-city（拋 `SearchUnsupportedError`），無法查開口整張票；去回同地的行程仍比較來回票與兩張單程。
- 核准後變更（2026-12-07，管理者決定）：「查詢之間間隔數秒」定義為我方每次 fli 呼叫之間間隔 3 秒；fli 內部對單次日期掃描發出的多個請求，由其內建限速（每秒最多 10 次）控制。原因：fli 每個日期各抓一次頁面，整年掃描每航段約 366 個請求，逐請求間隔 3 秒時一輪約需 12 小時，不可行。
