-- 初始資料表。時間一律存 ISO-8601 UTC 文字（例如 2026-12-04T01:17:00Z）；日期存 YYYY-MM-DD。
-- 已套用的遷移檔不得修改；之後的變更新增 0003_*.sql 以後的檔案。

-- 規則數值只存這一處（單列）。invite_code_hash 的演算法見 AGENTS.md「邀請碼雜湊」。
CREATE TABLE settings (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  default_threshold_pct INTEGER NOT NULL,
  threshold_min_pct INTEGER NOT NULL,
  threshold_max_pct INTEGER NOT NULL,
  subscriber_limit INTEGER NOT NULL CHECK (subscriber_limit >= 1),
  invite_code_hash TEXT,
  updated_at TEXT NOT NULL,
  CHECK (threshold_min_pct >= 1 AND threshold_min_pct <= threshold_max_pct AND threshold_max_pct <= 99),
  CHECK (default_threshold_pct BETWEEN threshold_min_pct AND threshold_max_pct)
);

-- 出發機場群；airport_codes 以逗號分隔（台北＝TPE,TSA）
CREATE TABLE origins (
  id TEXT PRIMARY KEY,
  name_zh TEXT NOT NULL,
  airport_codes TEXT NOT NULL,
  sort_order INTEGER NOT NULL
);

-- 目的地城市；country_code 為 ISO 3166-1 alpha-2，歐洲區域用 EU；airport_codes 以逗號分隔
CREATE TABLE destinations (
  id INTEGER PRIMARY KEY,
  country_code TEXT NOT NULL,
  country_name_zh TEXT NOT NULL,
  country_sort INTEGER NOT NULL,
  city_code TEXT NOT NULL UNIQUE,
  city_name_zh TEXT NOT NULL,
  airport_codes TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  sort_order INTEGER NOT NULL
);
CREATE INDEX idx_destinations_country ON destinations (country_code);

CREATE TABLE subscribers (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'disabled', 'unsubscribed')),
  manage_token_hash TEXT UNIQUE,
  threshold_pct INTEGER NOT NULL,
  max_price_twd INTEGER CHECK (max_price_twd IS NULL OR max_price_twd > 0),
  stops TEXT NOT NULL DEFAULT 'nonstop' CHECK (stops IN ('nonstop', 'one_stop')), -- one_stop＝最多 1 次轉機（含直飛）
  min_days INTEGER NOT NULL CHECK (min_days BETWEEN 1 AND 30),
  max_days INTEGER NOT NULL CHECK (max_days BETWEEN 1 AND 30),
  any_time INTEGER NOT NULL DEFAULT 0 CHECK (any_time IN (0, 1)), -- 隨時都行＝未來 12 個月
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  confirmed_at TEXT,
  CHECK (min_days <= max_days)
);
CREATE INDEX idx_subscribers_status ON subscribers (status);

-- destination_id 為 NULL＝勾整個國家（該國全部啟用城市，含日後新增的城市）
CREATE TABLE subscriber_destinations (
  id INTEGER PRIMARY KEY,
  subscriber_id INTEGER NOT NULL REFERENCES subscribers (id) ON DELETE CASCADE,
  country_code TEXT NOT NULL,
  destination_id INTEGER REFERENCES destinations (id) ON DELETE CASCADE
);
CREATE INDEX idx_subscriber_destinations_subscriber ON subscriber_destinations (subscriber_id);

CREATE TABLE subscriber_origins (
  subscriber_id INTEGER NOT NULL REFERENCES subscribers (id) ON DELETE CASCADE,
  origin_id TEXT NOT NULL REFERENCES origins (id),
  PRIMARY KEY (subscriber_id, origin_id)
);

CREATE TABLE subscriber_date_ranges (
  id INTEGER PRIMARY KEY,
  subscriber_id INTEGER NOT NULL REFERENCES subscribers (id) ON DELETE CASCADE,
  start_date TEXT NOT NULL,
  end_date TEXT NOT NULL,
  CHECK (start_date <= end_date)
);
CREATE INDEX idx_subscriber_date_ranges_subscriber ON subscriber_date_ranges (subscriber_id);

-- 確認連結（24 小時）、後台登入連結（15 分鐘）；只存雜湊，used_at 非空＝已失效
CREATE TABLE one_time_tokens (
  token_hash TEXT PRIMARY KEY,
  purpose TEXT NOT NULL CHECK (purpose IN ('confirm_subscription', 'admin_login')),
  subscriber_id INTEGER REFERENCES subscribers (id) ON DELETE CASCADE,
  email TEXT NOT NULL COLLATE NOCASE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  used_at TEXT
);
CREATE INDEX idx_one_time_tokens_email ON one_time_tokens (email, created_at);

CREATE TABLE admin_sessions (
  session_hash TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

-- 每航段、轉機類別一筆；prices_json 為整年每日最低價 {"YYYY-MM-DD": 價格(TWD), ...}
-- direction：outbound＝出發機場群→城市；return＝城市→出發機場群
CREATE TABLE leg_calendars_latest (
  direction TEXT NOT NULL CHECK (direction IN ('outbound', 'return')),
  origin_id TEXT NOT NULL REFERENCES origins (id),
  destination_id INTEGER NOT NULL REFERENCES destinations (id),
  stops TEXT NOT NULL CHECK (stops IN ('nonstop', 'one_stop')),
  source TEXT NOT NULL CHECK (source IN ('google', 'kiwi')),
  prices_json TEXT NOT NULL,
  scanned_at TEXT NOT NULL,
  PRIMARY KEY (direction, origin_id, destination_id, stops)
);

-- 每日歷史（當天第一輪寫入），價格走勢圖用；scan_date 為台灣日期
CREATE TABLE leg_calendars_daily (
  scan_date TEXT NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('outbound', 'return')),
  origin_id TEXT NOT NULL REFERENCES origins (id),
  destination_id INTEGER NOT NULL REFERENCES destinations (id),
  stops TEXT NOT NULL CHECK (stops IN ('nonstop', 'one_stop')),
  source TEXT NOT NULL CHECK (source IN ('google', 'kiwi')),
  prices_json TEXT NOT NULL,
  scanned_at TEXT NOT NULL,
  PRIMARY KEY (scan_date, direction, origin_id, destination_id, stops)
);

-- 每輪查價；slot_date 為台灣日期，attempt 1＝主排程、2＝重試
CREATE TABLE runs (
  id INTEGER PRIMARY KEY,
  slot TEXT NOT NULL CHECK (slot IN ('morning', 'evening')),
  slot_date TEXT NOT NULL,
  attempt INTEGER NOT NULL CHECK (attempt >= 1),
  status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed', 'skipped')),
  source TEXT CHECK (source IS NULL OR source IN ('google', 'kiwi')),
  stats_json TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX idx_runs_slot ON runs (slot_date, slot);

-- 行程鍵：出發機場群|目的地城市|回程機場群|去程日期|回程日期|轉機類別
CREATE TABLE confirmed_offers (
  id INTEGER PRIMARY KEY,
  run_id INTEGER NOT NULL REFERENCES runs (id),
  itinerary_key TEXT NOT NULL,
  origin_id TEXT NOT NULL REFERENCES origins (id),
  destination_id INTEGER NOT NULL REFERENCES destinations (id),
  return_origin_id TEXT NOT NULL REFERENCES origins (id),
  depart_date TEXT NOT NULL,
  return_date TEXT NOT NULL,
  stops TEXT NOT NULL CHECK (stops IN ('nonstop', 'one_stop')),
  price_twd INTEGER NOT NULL,
  typical_price_twd INTEGER NOT NULL,
  discount_pct REAL NOT NULL,
  airlines TEXT NOT NULL,
  ticket_type TEXT NOT NULL CHECK (ticket_type IN ('round_trip', 'two_one_way')),
  google_url TEXT,
  kiwi_price_twd INTEGER,
  kiwi_url TEXT,
  kiwi_self_transfer INTEGER CHECK (kiwi_self_transfer IS NULL OR kiwi_self_transfer IN (0, 1)),
  confirmed_at TEXT NOT NULL
);
CREATE INDEX idx_confirmed_offers_run ON confirmed_offers (run_id);

-- 寄信紀錄，兼不重複寄依據；digest_id 相同＝同一封彙整信（每日上限以 digest 計）
CREATE TABLE notifications (
  id INTEGER PRIMARY KEY,
  subscriber_id INTEGER NOT NULL REFERENCES subscribers (id) ON DELETE CASCADE,
  digest_id TEXT NOT NULL,
  run_id INTEGER REFERENCES runs (id),
  offer_id INTEGER REFERENCES confirmed_offers (id),
  itinerary_key TEXT NOT NULL,
  price_twd INTEGER NOT NULL,
  sent_at TEXT NOT NULL
);
CREATE INDEX idx_notifications_subscriber_key ON notifications (subscriber_id, itinerary_key);
CREATE INDEX idx_notifications_subscriber_sent ON notifications (subscriber_id, sent_at);

-- 正式 Log（唯一寫入者：查價程式 run_event_logger）；保留 90 天
CREATE TABLE run_events (
  id INTEGER PRIMARY KEY,
  timestamp TEXT NOT NULL,
  level TEXT NOT NULL CHECK (level IN ('INFO', 'WARNING', 'ERROR')),
  event TEXT NOT NULL,
  source TEXT NOT NULL,
  message TEXT NOT NULL,
  error_code TEXT,
  run_id INTEGER REFERENCES runs (id)
);
CREATE INDEX idx_run_events_timestamp ON run_events (timestamp);
CREATE INDEX idx_run_events_run ON run_events (run_id);
