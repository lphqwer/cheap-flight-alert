# 05 — Google Flights 掃描、即時確認與試跑

- Spec：`../spec.md`
- Blocked by：01 — 專案骨架、資料庫與可行性實測；02 — 查價判斷邏輯

## 交付成果

`run_price_check --slot <morning|evening> --dry-run` 能對真實 Google Flights 與測試用 D1 跑完整一輪：整理航段、掃描單程價格表並儲存、組合、計算一般價格、挑出候選、即時確認，最後把每位訂閱者的彙整信寫成檔案，存到 `<Data Root>/temporary/outbox/`。

## 驗收條件

- 只查詢測試資料中有人訂閱的航段；可從輸出核對實際查詢清單。
- `leg_calendars_latest` 有每個航段的整年價格；當天第一輪另外寫入 `leg_calendars_daily`。
- 新增一個從未查過的國家訂閱後，下一次試跑就產生該國的候選。
- 即時確認查不到、或價格已不符的候選不會出現在信件檔案中（以 fixtures 或注入的假回應重現）。
- 信件檔案含確認時間，以及 Google Flights 連結（或 01 實測後採用的備援連結），連結可開啟。
- 試跑不寄出任何信，也不寫入正式 D1。
- 查詢之間有間隔；輸出整輪耗時。
- `google_flights_client` 以 fixtures 測試。
