# 10 — 降低對 Google 的掃描請求量

- Spec：`../spec.md`（補充「核准後變更（2026-12-07，管理者核准）：降低對 Google 的掃描請求量」）
- Blocked by：07 — Kiwi 第二意見與備援掃描（已上線）

## 交付成果

上線後 58 個航段每天對 Google 約 2.6 萬個請求，容易被限流。在不改變訂閱者會收到什麼的前提下：近期（未來 3 個月）每輪都掃、遠期（3–12 個月）每個航段每週只在 morning 掃一次並分散到一週不同天、沒有航班的航段 7 天內不再掃；價格表改為合併而非覆寫；`runs.stats_json` 與試跑輸出看得出節省效果。

## 驗收條件

- 近期：morning 與 evening 每一輪、每個需要（且不在無航班跳過期間）的航段都掃今天起 3 個月。
- 遠期：每個航段每 7 天只在 morning 掃一次；哪一天由航段鍵的穩定雜湊（CRC32，不用內建 `hash()`）決定，不同航段分散在不同天。
- 合併：掃描範圍內以新結果取代（範圍內這次沒價格的日期移除），範圍外保留上次的價格，已過去的日期清掉；`leg_calendars_latest` 與當天第一輪的 `leg_calendars_daily` 都存合併後的整張表。
- 從未建立的航段（`leg_calendars_latest` 沒有該航段，或 Ticket 10 之前寫入）與機場清單已變更的航段，在 morning 或 evening 第一次遇到時都掃完整 12 個月（Spec 驗收 8 不退化）；其餘整年掃描只在 morning。新航段第一次就遇到 Kiwi 備援時，下一個 morning 補建遠期。
- 無航班：Google 掃描正常完成（沒有拋例外、fli 沒有任何日期載入失敗）、已有遠期基線，且合併後整張表沒有價格時，寫入空價格表；之後 7 天（台灣日期）內不掃該航段，第 7 天起的第一個 morning 重掃整年；掃到價格即恢復正常。有日期載入失敗而 0 天有價時寫入的空表不帶遠期基線，不算無航班、下一個 morning 補查。遠期仍有價格的航段（季節航線）不算無航班。Kiwi 寫入的空表不觸發跳過。
- fli 在「正常但沒有航班」「部分日期沒載入」「全部失敗」時的實際行為以注入的頁面結果測試。
- Kiwi 備援掃描維持所有航段只掃 3 個月，合併規則相同；evening 與 Kiwi 備援輪的組合、一般價格、候選仍只用近期 3 個月，morning 用合併後的 12 個月。
- `runs.stats_json` 增加 `legs_near`、`legs_far`、`legs_skipped_no_flight`、`google_scan_calls`、`google_scan_dates`；試跑輸出逐航段列出本輪「近期／整年（輪到遠期、新航段、無航班重試…）／跳過（無航班，某日重試）」。
- 以拋棄式本機 D1 與注入的假 client 連續模擬多天 morning／evening 驗證上述行為。
- 不得退化：候選上限（每輪 15、每城市 5）、Kiwi 接手確認、`confirm_unavailable`、寄信前先寫紀錄、試跑不寄信不寫正式 D1、`runs.source`、一般價格少於 7 個日期不判斷。
- （Review r1）新增 `migrations/0007`：`leg_calendars_latest.airports`、`far_scanned_at`，舊資料 NULL＝尚未建立。Ticket 10 之前寫入的空表與只有 3 個月的表、機場清單已變更的表，第一次遇到時不分時段掃整年且不沿用舊價格；`leg_calendars_daily` 保留。
- （Review r1、r2）掃描有日期沒載入時，範圍內沒拿到價格的舊日期保留（遠期 7 個日期少 1 個沒載入時，候選不消失）。整年掃描沒載入 ≤10%（`MAX_UNLOADED_RATIO`）算完成本週期；>10% 時 `far_scanned_at` 設為 NULL（r3），下一個 morning 補查。遠期嚴格超過 7 天未完整更新時下一個 morning 補查。
- （Review r2）同一航段的整年掃描一天最多一次：evening（首次建立、機場變更除外）與今天已寫入過的 morning 重試輪只掃近期；首次建立明顯被限流時近期價格照常寫入、遠期等下一個 morning。連續多天注入低於與高於 10% 的部分載入失敗驗證。試跑輸出的原因字串與實際觸發條件一致（穩定狀態為「整年（輪到遠期）」）。
- （Review r1）Google 與 Kiwi 掃描都失敗的輪次，`stats_json` 仍含已累加的掃描計數。
- （Review r3）整年掃描 >10% 未載入時 `far_scanned_at` 設為 NULL（待補查），下一個 morning 一定補查，不論舊基線多新。無航班的到期日以 `far_scanned_at`（最近一次完整整年掃描）計，不以任何一次寫入的 `scanned_at` 計；到期後的 evening 掃近期。
- （Review r3）排程判斷整理為明確的狀態表（未建立／待補查／無航班／逾期／新鮮，見 `docs/planning/architecture.md`「航段掃描狀態表」與 `services/scan_planner.py`），以「狀態 × 時段（morning、morning 重試、evening、Kiwi 備援輪）× 本輪結果（完整、≤10% 未載入、>10% 未載入、乾淨回空）」表格測試驗證：Google 正常時遠期不超過 8 天沒有完整掃描、本輪整年沒完成時下一個 morning 補查、同一航段一天最多一次整年掃描（寫表前就整輪失敗的重試除外）。
- 部署順序：先對正式 D1 套用 0007，再讓查價程式的新版生效。

## 必要寫入範圍

- `migrations/0007_leg_calendars_latest_scan_state.sql`（新增）、`execution/price_check/services/scan_planner.py`（新增）、`run_price_check.py`、`integrations/google_flights_client.py` 與對應測試。
- `docs/planning/architecture.md`（請求量估算）、`spec.md` 補充、`AGENTS.md`。
