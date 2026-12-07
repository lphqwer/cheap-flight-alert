-- Ticket 09（Review B-4）：後台價格走勢依單一航段查每日歷史。
-- 主鍵以 scan_date 開頭，單一航段查詢需掃整張表（一年最多約 3 出發地 × 47 城市 × 2 方向 × 2 轉機類別 × 365 天 ≈ 20 萬列）；
-- 以航段欄位為前綴的索引讓每次查詢只讀該航段的列（每年最多 365 列）。每列寫入多一筆索引項，每天最多數百筆。
CREATE INDEX idx_leg_calendars_daily_route ON leg_calendars_daily (direction, origin_id, destination_id, stops, scan_date);
