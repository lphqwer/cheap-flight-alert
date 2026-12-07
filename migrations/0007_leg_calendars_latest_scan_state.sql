-- Ticket 10（2026-12-07 管理者核准）：價格表改為合併後，需要知道每張表的基線是否由新版查價程式建立。
-- airports：寫入時掃描的機場（"出發機場群>抵達機場群"，如 "TPE,TSA>NRT,HND"）；與目前 origins／destinations 的
--   airport_codes 不一致（後台改了機場清單）或為 NULL（Ticket 10 之前寫入）時，查價程式視為未建立、重掃整年且不沿用舊價格。
-- far_scanned_at：最近一次 Google「大致完整」（沒載入的日期 ≤ 10%）掃完整年的時間（ISO-8601 UTC）；
--   NULL＝待補查（尚未建立、整年掃描沒載入 > 10%、或有日期沒載入的空表），下一個 morning 掃整年。
--   無航班的 7 天到期日也以它計。狀態表見 docs/planning/architecture.md「航段掃描狀態表」。
-- 兩欄舊資料預設 NULL＝尚未建立。leg_calendars_daily 不變。
ALTER TABLE leg_calendars_latest ADD COLUMN airports TEXT;
ALTER TABLE leg_calendars_latest ADD COLUMN far_scanned_at TEXT;
