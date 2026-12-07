-- Ticket 10（2026-12-07 管理者核准）：價格表改為合併後，需要知道每張表的基線是否由新版查價程式建立。
-- airports：寫入時掃描的機場（"出發機場群>抵達機場群"，如 "TPE,TSA>NRT,HND"）；與目前 origins／destinations 的
--   airport_codes 不一致（後台改了機場清單）或為 NULL（Ticket 10 之前寫入）時，查價程式視為未建立、重掃整年且不沿用舊價格。
-- far_scanned_at：最近一次 Google 完整（沒有日期載入失敗）掃完整年的時間（ISO-8601 UTC）；NULL＝遠期基線尚未建立。
-- 兩欄舊資料預設 NULL＝尚未建立。leg_calendars_daily 不變。
ALTER TABLE leg_calendars_latest ADD COLUMN airports TEXT;
ALTER TABLE leg_calendars_latest ADD COLUMN far_scanned_at TEXT;
